"""Offline SQLite research journal tests.

Only temporary directories are used; no network, no broker code and no
production output paths are touched.
"""

from __future__ import annotations

import copy
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.persistence.research_schema import SCHEMA
from contextlib import closing

from backend.persistence.research_journal import (
    ResearchJournal,
    classify_report,
    trade_key,
)


def sample_report(**overrides) -> dict:
    report = {
        "mode": "PAPER ONLY",
        "data_label": "synthetic",
        "starting_cash": 20_000_000,
        "equity": 20_050_000,
        "state": {
            "config_hash": "config-hash-1",
            "cash": 18_500_000,
            "realized": 4_890,
            "fees": 110,
            "positions": {},
            "daily": {"date": "2026-12-15"},
            "session_outcome": {
                "status": "complete",
                "detail": "Reached the configured close; end-of-session performance report saved.",
            },
        },
        "config": {
            "starting_cash_inr": 100000,
            "strategy": {
                "strategies": ["opening_range", "vwap"],
                "evaluation_mode": "independent",
                "signal_mode": "historical",
            },
        },
        "curve": [{"at": "2026-12-15T04:30:00+00:00", "value": 20_000_000}],
        "fills": [{
            "at": "2026-12-15T04:30:00+00:00",
            "symbol": "TEST-EQ",
            "side": "BUY",
            "qty": 10,
            "price": 10_000,
            "fee": 50,
            "pnl": 0,
            "reason": "opening_range: BUY",
            "strategy": "opening_range",
            "portfolio": "opening_range",
            "exit_reason": None,
        }],
        "strategy": {
            "as_of": "2026-12-14",
            "session_date": "2026-12-15",
            "signal_mode": "historical",
            "evaluation_mode": "independent",
            "strategies": ["opening_range", "vwap"],
            "data_source": "historical_cache",
            "quote_source": "quote_file",
            "scan_error": None,
            "scan": {
                "as_of": "2026-12-14",
                "candidates": [{
                    "symbol": "TEST-EQ",
                    "token": "12345",
                    "rejection_reason": "Screened out: low liquidity",
                    "failures": ["Score below threshold"],
                    "signals": [{
                        "strategy": "opening_range",
                        "side": "BUY",
                        "confidence": 0.7,
                        "entry_inr": 100.0,
                        "stop_inr": 95.0,
                        "target_inr": 110.0,
                        "reason": "ORB breakout",
                        "as_of": "2026-12-14",
                    }],
                }],
                "rejected_sample": [{
                    "symbol": "SLOW-EQ",
                    "reason": "Median turnover below floor",
                }],
            },
            "portfolios": {
                "opening_range": {
                    "strategy": "opening_range",
                    "settings": {
                        "strategy": "opening_range",
                        "starting_capital_inr": 100000.0,
                        "evaluation_mode": "independent",
                    },
                    "starting_capital_paise": 10_000_000,
                    "cash_paise": 9_999_000,
                    "realized_pnl_paise": 4_890,
                    "fees_paid_paise": 110,
                    "unrealized_pnl_paise": 0,
                    "equity_paise": 10_004_890,
                    "peak_equity_paise": 10_004_890,
                    "max_drawdown_paise": 0,
                    "open_positions": {},
                    "analytics": {
                        "total_trades": 1,
                        "winning_trades": 1,
                        "net_pnl_paise": 4_890,
                        "net_pnl_inr": 48.9,
                        "fees_paise": 110,
                        "fees_inr": 1.1,
                        "evidence_level": "limited",
                    },
                    "performance": {"total_trades": 1, "net_pnl_inr": 48.9},
                    "status": {"open_positions": 0},
                    "closed_trades": [{
                        "symbol": "TEST-EQ",
                        "token": "12345",
                        "strategy": "opening_range",
                        "side": "BUY",
                        "quantity": 10,
                        "entry_price_paise": 10_000,
                        "exit_price_paise": 10_500,
                        "entry_date": "2026-12-15",
                        "exit_date": "2026-12-15",
                        "entry_fee_paise": 50,
                        "exit_fee_paise": 60,
                        "gross_pnl_paise": 5_000,
                        "net_pnl_paise": 4_890,
                        "exit_reason": "target",
                        "signal_confidence": 0.7,
                    }],
                    "equity_curve": [
                        {"at": "2026-12-15T04:30:00+00:00", "value": 10_000_000},
                        {"at": "2026-12-15T05:30:00+00:00", "value": 10_004_890},
                    ],
                },
                "vwap": {
                    "strategy": "vwap",
                    "settings": {
                        "strategy": "vwap",
                        "starting_capital_inr": 100000.0,
                        "evaluation_mode": "independent",
                    },
                    "starting_capital_paise": 10_000_000,
                    "cash_paise": 10_000_000,
                    "realized_pnl_paise": 0,
                    "fees_paid_paise": 0,
                    "unrealized_pnl_paise": 0,
                    "equity_paise": 10_000_000,
                    "peak_equity_paise": 10_000_000,
                    "max_drawdown_paise": 0,
                    "open_positions": {},
                    "analytics": {
                        "total_trades": 0,
                        "winning_trades": 0,
                        "losing_trades": 0,
                        "breakeven_trades": 0,
                        "net_pnl_paise": 0,
                        "fees_paise": 0,
                        "gross_pnl_inr": 0.0,
                        "fees_inr": 0.0,
                        "net_pnl_inr": 0.0,
                        "win_rate": None,
                        "average_win_inr": None,
                        "average_loss_inr": None,
                        "profit_factor": None,
                        "expectancy_inr": None,
                        "return_pct": None,
                        "max_drawdown_inr": None,
                        "max_drawdown_pct": None,
                        "exit_reasons": {},
                        "open_positions": 0,
                        "starting_capital_inr": 100000.0,
                        "fees_paid_inr": 0.0,
                        "realized_pnl_inr": 0.0,
                        "unrealized_pnl_inr": 0.0,
                        "insufficient_evidence": True,
                        "evidence_level": "none",
                        "unavailable_metrics": {
                            "win_rate": "No closed trades.",
                            "profit_factor": "No closed trades.",
                            "expectancy_inr": "No closed trades.",
                            "return_pct": "No closed trades.",
                            "average_win_inr": "No winning closed trades.",
                            "average_loss_inr": "No losing closed trades.",
                            "max_drawdown_inr": "Equity history requires at least two observations.",
                            "max_drawdown_pct": "Equity history requires at least two observations.",
                        },
                    },
                    "performance": {"total_trades": 0, "net_pnl_inr": 0.0},
                    "status": {"open_positions": 0},
                    "closed_trades": [],
                    "equity_curve": [
                        {"at": "2026-12-15T04:30:00+00:00", "value": 10_000_000},
                    ],
                },
            },
            "rejections": [
                "TEST-EQ opening_range BUY: Insufficient cash for one share.",
                "TEST-EQ vwap SELL: No open PAPER position in this vwap portfolio (long-only).",
            ],
            "verification": {
                "market_data": {
                    "symbols": {
                        "TEST-EQ": {
                            "source": "historical_cache",
                            "observed_at": "2026-12-14T10:00:00+00:00",
                            "bar_count": 375,
                            "first_bar_at": "2026-12-14T03:45:00+00:00",
                            "last_bar_at": "2026-12-14T10:00:00+00:00",
                            "skipped_rows": 0,
                            "rejected_provider_bars": 0,
                            "cache_written": False,
                            "holdout_touched": False,
                            "rejection_reason": None,
                            "error": None,
                        },
                        "STALE-EQ": {
                            "source": "live_read_only",
                            "observed_at": "2026-12-14T10:00:00+00:00",
                            "bar_count": 0,
                            "cache_written": False,
                            "holdout_touched": False,
                            "rejection_reason": "No complete bar",
                            "error": "Stale quote",
                        },
                    },
                },
            },
        },
    }
    for key, value in overrides.items():
        if key == "state" and isinstance(value, dict):
            report["state"].update(value)
        elif key == "strategy" and isinstance(value, dict):
            report["strategy"].update(value)
        else:
            report[key] = value
    return report


class ClassifyReportTests(unittest.TestCase):
    def test_synthetic_strategy_report_classified_without_overstating(self):
        meta = classify_report(sample_report())
        self.assertEqual(meta["classification"], "synthetic_paper")
        self.assertTrue(meta["is_synthetic"])
        self.assertFalse(meta["is_live_paper"])
        self.assertFalse(meta["is_incomplete"])
        self.assertEqual(meta["completion_status"], "complete")
        self.assertEqual(meta["evaluation_mode"], "independent")
        self.assertEqual(meta["signal_mode"], "historical")
        self.assertEqual(meta["strategies"], ["opening_range", "vwap"])
        self.assertEqual(meta["session_date"], "2026-12-15")
        self.assertEqual(meta["signal_date"], "2026-12-14")

    def test_live_paper_and_historical_strategy_classifications(self):
        live = sample_report()
        live["data_label"] = "external"
        live["strategy"]["signal_mode"] = "live"
        live["config"]["strategy"]["signal_mode"] = "live"
        live["strategy"]["data_source"] = "live_read_only"
        meta = classify_report(live)
        self.assertEqual(meta["classification"], "live_paper")
        self.assertTrue(meta["is_live_paper"])
        self.assertFalse(meta["is_synthetic"])

        historical = copy.deepcopy(live)
        historical["data_label"] = "external"
        historical["strategy"]["signal_mode"] = "historical"
        meta = classify_report(historical)
        self.assertEqual(meta["classification"], "historical_cache_paper")
        self.assertFalse(meta["is_live_paper"])
        self.assertFalse(meta["is_synthetic"])

        # A synthetic-labeled report is never promoted to live evidence even
        # when its strategy block declares live signal mode.
        synthetic_live = copy.deepcopy(live)
        synthetic_live["data_label"] = "synthetic"
        meta = classify_report(synthetic_live)
        self.assertEqual(meta["classification"], "synthetic_paper")
        self.assertTrue(meta["is_synthetic"])
        self.assertFalse(meta["is_live_paper"])

    def test_report_without_strategy_block_is_historical_replay(self):
        meta = classify_report({
            "data_label": "historical",
            "state": {"session_outcome": {"status": "complete"}},
        })
        self.assertEqual(meta["classification"], "historical_replay")
        self.assertIsNone(meta["evaluation_mode"])
        self.assertIsNone(meta["signal_mode"])
        self.assertEqual(meta["strategies"], [])
        self.assertEqual(meta["completion_status"], "complete")

    def test_running_unknown_and_incomplete_outcomes_are_incomplete(self):
        for status, expected in (
            ("running", "running"),
            ("incomplete", "incomplete"),
            ("stopped", "unknown"),
            ("unexpected-status", "unknown"),
        ):
            with self.subTest(status=status):
                report = sample_report()
                report["state"]["session_outcome"]["status"] = status
                meta = classify_report(report)
                self.assertEqual(meta["completion_status"], expected)
                self.assertTrue(meta["is_incomplete"])

    def test_shared_mode_falls_back_to_shared_evaluation_mode(self):
        report = sample_report()
        del report["strategy"]["evaluation_mode"]
        del report["config"]["strategy"]["evaluation_mode"]
        meta = classify_report(report, source="unit-test")
        self.assertEqual(meta["evaluation_mode"], "shared")
        self.assertEqual(meta["source"], "unit-test")

    def test_strategies_and_dates_fall_back_to_config_and_daily_state(self):
        report = sample_report()
        del report["strategy"]["strategies"]
        report["strategy"].pop("session_date", None)
        report["strategy"]["as_of"] = "2026-12-14"
        report["state"]["daily"] = {"date": "2026-12-15"}
        meta = classify_report(report)
        self.assertEqual(meta["strategies"], ["opening_range", "vwap"])
        self.assertEqual(meta["session_date"], "2026-12-15")


class ResearchJournalPersistenceTests(unittest.TestCase):
    def test_legacy_trade_schema_preserves_rows_and_new_planned_risk(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "legacy.sqlite3"
            legacy = SCHEMA.replace(",\n    planned_risk_paise INTEGER", "")
            with closing(sqlite3.connect(db_path)) as connection, connection:
                connection.executescript(legacy)
                connection.execute(
                    "INSERT INTO research_trades "
                    "(trade_key, session_id, portfolio, strategy, symbol, quantity, entry_price_paise, exit_price_paise) "
                    "VALUES ('old', 'legacy', 'opening_range', 'opening_range', 'LEGACY-EQ', 1, 100, 110)"
                )
            journal = ResearchJournal(db_path)
            journal.ensure_schema()
            journal.ensure_schema()
            report = sample_report()
            report["strategy"]["portfolios"]["opening_range"]["closed_trades"][0]["planned_risk_paise"] = 315
            journal.record_report(report, session_id="current")
            self.assertEqual(journal.list_trades("current")[0]["planned_risk_paise"], 315)
            with journal.connect(read_only=True) as connection:
                old = connection.execute("SELECT * FROM research_trades WHERE trade_key='old'").fetchone()
                self.assertEqual(old["symbol"], "LEGACY-EQ")
                self.assertIsNone(old["planned_risk_paise"])

    def test_concurrent_writers_deduplicate_the_same_report(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            journal.ensure_schema()
            report = sample_report()
            with ThreadPoolExecutor(max_workers=4) as workers:
                outcomes = list(workers.map(
                    lambda _: journal.record_report(report, session_id="same-session"),
                    range(8),
                ))
            self.assertEqual(sum(not item["deduplicated"] for item in outcomes), 1)
            self.assertEqual(len(journal.list_sessions()), 1)

    def test_signal_observation_keeps_scan_instant_separate_from_trading_date(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            report = sample_report()
            at = "2026-12-15T04:10:07+00:00"
            report["strategy"]["scan"]["observed_at"] = at
            journal.record_report(report, session_id="timed")
            with journal.connect(read_only=True) as db:
                rows = db.execute("SELECT DISTINCT observed_at FROM research_signals").fetchall()
            self.assertEqual([row[0] for row in rows], [at])

    def test_record_report_persists_all_research_records_and_deduplicates(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            report = sample_report()
            first = journal.record_report(
                report,
                session_id="sess-test-1",
                recorded_at="2026-12-15T10:00:00+00:00",
                source="unit_test",
                report_path=str(Path(folder) / "report.json"),
                provenance={"paper_only": True, "output_directory": folder},
            )
            self.assertFalse(first["deduplicated"])
            self.assertEqual(first["session_id"], "sess-test-1")
            self.assertEqual(first["classification"], "synthetic_paper")
            self.assertEqual(first["completion_status"], "complete")

            second = journal.record_report(
                report,
                session_id="sess-other-should-not-replace",
                recorded_at="2026-12-15T10:05:00+00:00",
                source="unit_test_duplicate",
            )
            self.assertTrue(second["deduplicated"])
            self.assertEqual(second["session_id"], "sess-test-1")
            self.assertEqual(second["report_sha256"], first["report_sha256"])
            # Duplicate hashes never move the existing session or duplicate rows.
            sessions = journal.list_sessions()
            self.assertEqual(len(sessions), 1)
            session = sessions[0]
            self.assertEqual(session["session_id"], "sess-test-1")
            self.assertEqual(session["source"], "unit_test")
            self.assertEqual(session["recorded_at"], "2026-12-15T10:00:00+00:00")
            self.assertEqual(session["classification"], "synthetic_paper")
            self.assertTrue(session["is_synthetic"])
            self.assertFalse(session["is_incomplete"])
            self.assertTrue(session["is_complete"])
            self.assertEqual(session["evaluation_mode"], "independent")
            self.assertEqual(session["outcome_status"], "complete")
            self.assertEqual(session["strategies"], ["opening_range", "vwap"])
            self.assertEqual(session["provenance"]["paper_only"], True)
            self.assertEqual(session["provenance"]["source"], "unit_test")
            self.assertIn("report.json", session["provenance"]["report_path"])

            portfolios = journal.list_portfolios("sess-test-1")
            self.assertEqual([row["strategy"] for row in portfolios],
                             ["opening_range", "vwap"])
            by_name = {row["strategy"]: row for row in portfolios}
            self.assertEqual(by_name["opening_range"]["starting_capital_inr"], 100000.0)
            self.assertEqual(by_name["opening_range"]["analytics"]["total_trades"], 1)
            self.assertEqual(by_name["opening_range"]["analytics"]["net_pnl_inr"], 48.9)
            self.assertEqual(by_name["opening_range"]["closed_trades"], 1)
            self.assertEqual(by_name["opening_range"]["max_drawdown_paise"], 0)
            self.assertEqual(by_name["opening_range"]["settings"]["evaluation_mode"],
                             "independent")
            self.assertEqual(by_name["vwap"]["closed_trades"], 0)
            self.assertTrue(by_name["vwap"]["analytics"]["insufficient_evidence"])
            self.assertIsNone(by_name["vwap"]["analytics"]["win_rate"])

            trades = journal.list_trades("sess-test-1")
            self.assertEqual(len(trades), 1)
            trade = trades[0]
            self.assertEqual(trade["portfolio"], "opening_range")
            self.assertEqual(trade["strategy"], "opening_range")
            self.assertEqual(trade["symbol"], "TEST-EQ")
            self.assertEqual(trade["net_pnl_paise"], 4_890)
            self.assertEqual(trade["net_pnl_inr"], 48.9)
            self.assertEqual(trade["entry_price_inr"], 100.0)
            self.assertEqual(trade["fees_inr"], 1.1)
            self.assertEqual(journal.list_trades("sess-test-1", strategy="vwap"), [])
            self.assertEqual(len(journal.list_trades("sess-test-1", symbol="TEST-EQ")), 1)
            self.assertEqual(len(journal.list_trades("sess-test-1", exit_reason="target")), 1)
            self.assertEqual(journal.list_trades("sess-test-1", exit_reason="stop"), [])
            key = trade["trade_key"]
            self.assertEqual(key, trade_key("sess-test-1", {
                "portfolio": "opening_range",
                "strategy": "opening_range",
                "symbol": "TEST-EQ",
                "entry_date": "2026-12-15",
                "exit_date": "2026-12-15",
                "entry_price_paise": 10_000,
                "exit_price_paise": 10_500,
                "quantity": 10,
                "exit_reason": "target",
            }))
            self.assertEqual(journal.get_trade(key)["symbol"], "TEST-EQ")
            self.assertIsNone(journal.get_trade(key, session_id="other-session"))
            matched = journal.get_trade(key, session_id="sess-test-1")
            self.assertEqual(matched["session_id"], "sess-test-1")
            self.assertEqual(matched["net_pnl_inr"], 48.9)

            fills = journal.list_fills("sess-test-1")
            self.assertEqual(len(fills), 1)
            self.assertEqual(fills[0]["portfolio"], "opening_range")
            self.assertEqual(fills[0]["side"], "BUY")
            self.assertEqual(fills[0]["quantity"], 10)
            self.assertEqual(fills[0]["price_paise"], 10_000)
            self.assertEqual(fills[0]["fee_paise"], 50)
            self.assertEqual(len(journal.list_fills("sess-test-1", strategy="vwap")), 0)
            self.assertEqual(len(journal.list_fills("sess-test-1", symbol="TEST-EQ")), 1)

            signals = journal.list_signals("sess-test-1")
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0]["strategy"], "opening_range")
            self.assertEqual(signals[0]["entry_paise"], 10_000)
            self.assertEqual(signals[0]["stop_paise"], 9_500)
            self.assertEqual(signals[0]["target_paise"], 11_000)
            self.assertEqual(len(journal.list_signals("sess-test-1", side="buy")), 1)
            self.assertEqual(len(journal.list_signals("sess-test-1", strategy="vwap")), 0)

            rejections = journal.list_rejections("sess-test-1")
            categories = sorted(row["category"] for row in rejections)
            self.assertIn("execution", categories)
            self.assertIn("market_data", categories)
            self.assertIn("scan", categories)
            self.assertIn("signal", categories)
            self.assertIn("signal_failure", categories)
            execution = [row for row in rejections if row["category"] == "execution"]
            self.assertTrue(any(row["strategy"] == "opening_range"
                                and row["symbol"] == "TEST-EQ"
                                and "Insufficient cash" in row["reason"]
                                for row in execution))
            summary = journal.rejection_summary("sess-test-1")
            self.assertEqual(summary["total"], len(rejections))
            self.assertEqual(summary["by_category"]["execution"], 2)
            self.assertEqual(summary["by_strategy"]["opening_range"], 1)
            self.assertEqual(
                sum(item["count"] for item in summary["top_reasons"]),
                len(rejections),
            )

            equity = journal.equity_history("sess-test-1")
            self.assertEqual(equity["session_id"], "sess-test-1")
            self.assertEqual(set(equity["portfolios"]), {"opening_range", "vwap"})
            self.assertEqual(len(equity["portfolios"]["opening_range"]), 2)
            self.assertEqual(equity["portfolios"]["opening_range"][1]["equity_paise"],
                             10_004_890)
            self.assertEqual(equity["portfolios"]["opening_range"][1]["equity_inr"],
                             100048.9)

            market = journal.market_data_health("sess-test-1")
            self.assertEqual(market["session_id"], "sess-test-1")
            self.assertEqual(market["signal_mode"], "historical")
            self.assertEqual(market["evaluation_mode"], "independent")
            self.assertEqual(market["data_source"], "historical_cache")
            self.assertEqual(market["quote_source"], "quote_file")
            self.assertEqual([row["symbol"] for row in market["symbols"]],
                             ["STALE-EQ", "TEST-EQ"])
            self.assertEqual(market["counts"]["symbols"], 2)
            self.assertEqual(market["counts"]["with_bars"], 1)
            self.assertEqual(market["counts"]["with_errors"], 1)
            self.assertFalse(market["counts"]["cache_written"])
            self.assertFalse(market["counts"]["holdout_touched"])
            stale = next(row for row in market["symbols"] if row["symbol"] == "STALE-EQ")
            self.assertEqual(stale["error"], "Stale quote")

            full = journal.get_session()
            self.assertEqual(full["session_id"], "sess-test-1")
            self.assertEqual(len(full["portfolios"]), 2)
            self.assertEqual(full["equity"]["portfolios"]["vwap"][0]["equity_paise"],
                             10_000_000)
            self.assertEqual(full["market_data"]["counts"]["symbols"], 2)
            self.assertEqual(full["rejections_summary"]["total"], len(rejections))
            self.assertEqual(full["report"]["mode"], "PAPER ONLY")
            self.assertEqual(journal.get_report("sess-test-1")["data_label"], "synthetic")
            self.assertNotIn("report", journal.get_session(include_report=False))

    def test_repeated_write_same_session_updates_but_preserves_prior_trades(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            running = sample_report()
            running["state"]["session_outcome"] = {
                "status": "running", "detail": "Strategy scan complete.",
            }
            running["strategy"]["portfolios"]["opening_range"]["closed_trades"] = []
            running["strategy"]["portfolios"]["opening_range"]["analytics"]["total_trades"] = 0
            first = journal.record_report(
                running, session_id="sess-update",
                recorded_at="2026-12-15T05:00:00+00:00",
            )
            self.assertFalse(first["deduplicated"])
            self.assertEqual(journal.list_sessions()[0]["completion_status"], "running")
            self.assertTrue(journal.list_sessions()[0]["is_incomplete"])
            self.assertEqual(journal.list_trades("sess-update"), [])

            complete = sample_report()
            second = journal.record_report(
                complete, session_id="sess-update",
                recorded_at="2026-12-15T10:00:00+00:00",
            )
            self.assertFalse(second["deduplicated"])
            sessions = journal.list_sessions()
            self.assertEqual(len(sessions), 1)
            self.assertEqual(sessions[0]["completion_status"], "complete")
            self.assertFalse(sessions[0]["is_incomplete"])
            self.assertEqual(sessions[0]["first_recorded_at"],
                             "2026-12-15T05:00:00+00:00")
            self.assertEqual(sessions[0]["recorded_at"],
                             "2026-12-15T10:00:00+00:00")
            self.assertEqual(len(journal.list_trades("sess-update")), 1)
            self.assertEqual(journal.get_report("sess-update")["state"]
                             ["session_outcome"]["status"], "complete")

    def test_equity_upsert_only_updates_corrected_points(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            baseline = sample_report()
            journal.record_report(baseline, session_id="equity")
            with journal.connect() as db:
                db.execute("CREATE TABLE observed_equity_updates (value INTEGER)")
                db.execute("""
                    CREATE TRIGGER count_equity_update AFTER UPDATE ON research_equity
                    BEGIN
                        INSERT INTO observed_equity_updates VALUES (NEW.equity_paise);
                    END
                """)

            revised = sample_report()
            curve = revised["strategy"]["portfolios"]["opening_range"]["equity_curve"]
            curve[-1]["value"] += 1
            curve.append({"at": "2026-12-15T06:00:00+00:00", "value": 10_005_000})
            journal.record_report(revised, session_id="equity")

            with journal.connect(read_only=True) as db:
                rows = db.execute("SELECT value FROM observed_equity_updates").fetchall()
                self.assertEqual([row[0] for row in rows], [10_004_891])
            points = journal.equity_history("equity")["portfolios"]["opening_range"]
            self.assertEqual([row["equity_paise"] for row in points],
                             [10_000_000, 10_004_891, 10_005_000])

    def test_same_day_identical_trades_use_distinct_timestamps_and_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            report = sample_report()
            template = report["strategy"]["portfolios"]["opening_range"]["closed_trades"][0]
            first = dict(
                template,
                entry_at="2026-12-15T04:30:00+00:00",
                exit_at="2026-12-15T05:00:00+00:00",
            )
            second = dict(
                template,
                entry_at="2026-12-15T06:00:00+00:00",
                exit_at="2026-12-15T06:30:00+00:00",
            )
            report["strategy"]["portfolios"]["opening_range"]["closed_trades"] = [
                first, second,
            ]
            journal.record_report(
                report, session_id="sess-timestamps",
                recorded_at="2026-12-15T10:00:00+00:00",
            )
            trades = journal.list_trades("sess-timestamps")
            self.assertEqual(len(trades), 2)
            self.assertEqual(len({trade["trade_key"] for trade in trades}), 2)
            self.assertEqual(
                sorted((trade["entry_at"], trade["exit_at"]) for trade in trades),
                sorted([
                    ("2026-12-15T04:30:00+00:00", "2026-12-15T05:00:00+00:00"),
                    ("2026-12-15T06:00:00+00:00", "2026-12-15T06:30:00+00:00"),
                ]),
            )
            self.assertNotEqual(trade_key("sess-timestamps", first),
                                trade_key("sess-timestamps", second))
            self.assertNotEqual(trade_key("sess-timestamps", template),
                                trade_key("sess-timestamps", first))
            # The same instant in another offset or a datetime normalizes equally.
            ist = timezone(timedelta(hours=5, minutes=30))
            normalized = dict(
                first,
                entry_at=datetime(2026, 12, 15, 10, 0, tzinfo=ist),
                exit_at=datetime(2026, 12, 15, 10, 30, tzinfo=ist),
            )
            self.assertEqual(trade_key("sess-timestamps", first),
                             trade_key("sess-timestamps", normalized))
            # Re-recording the report does not duplicate timestamped trades.
            duplicate = journal.record_report(
                report, session_id="sess-timestamps",
                recorded_at="2026-12-15T10:05:00+00:00",
            )
            self.assertTrue(duplicate["deduplicated"])
            self.assertEqual(len(journal.list_trades("sess-timestamps")), 2)

    def test_distinct_sessions_are_preserved_and_filterable(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            journal.record_report(
                sample_report(),
                session_id="sess-synthetic",
                recorded_at="2026-12-15T10:00:00+00:00",
            )
            live = sample_report()
            live["data_label"] = "external"
            live["strategy"]["signal_mode"] = "live"
            live["strategy"]["data_source"] = "live_read_only"
            live["state"]["session_outcome"]["status"] = "incomplete"
            journal.record_report(
                live,
                session_id="sess-live",
                recorded_at="2026-12-15T11:00:00+00:00",
            )
            replay = {
                "data_label": "historical",
                "starting_cash": 100_000,
                "equity": 100_500,
                "state": {
                    "cash": 100_500,
                    "realized": 500,
                    "fees": 10,
                    "positions": {},
                    "session_outcome": {"status": "complete", "detail": "Replay done."},
                },
                "curve": [
                    {"at": "2026-12-01T04:00:00+00:00", "value": 100_000},
                    {"at": "2026-12-01T05:00:00+00:00", "value": 100_500},
                ],
            }
            journal.record_report(
                replay,
                session_id="sess-replay",
                recorded_at="2026-12-15T09:00:00+00:00",
            )
            sessions = journal.list_sessions()
            self.assertEqual(len(sessions), 3)
            self.assertEqual({row["session_id"] for row in sessions},
                             {"sess-synthetic", "sess-live", "sess-replay"})
            # Ordered by last recorded time descending.
            self.assertEqual([row["session_id"] for row in sessions],
                             ["sess-live", "sess-synthetic", "sess-replay"])
            live_rows = journal.list_sessions(classification="live_paper")
            self.assertEqual([row["session_id"] for row in live_rows], ["sess-live"])
            self.assertTrue(live_rows[0]["is_live_paper"])
            self.assertTrue(live_rows[0]["is_incomplete"])
            self.assertEqual(journal.list_sessions(is_live_paper=True)[0]["session_id"],
                             "sess-live")
            self.assertEqual(
                [row["session_id"] for row in journal.list_sessions(completion_status="complete")],
                ["sess-synthetic", "sess-replay"],
            )
            self.assertEqual(
                [row["session_id"] for row in journal.list_sessions(classification="historical_replay")],
                ["sess-replay"],
            )
            # Legacy curve stored under the shared portfolio for replay reports.
            equity = journal.equity_history("sess-replay")
            self.assertEqual(set(equity["portfolios"]), {"shared"})
            self.assertEqual(len(equity["portfolios"]["shared"]), 2)

    def test_read_only_queries_on_missing_database_return_explicit_empty_shapes(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "missing" / "research.sqlite3")
            self.assertFalse(journal.path.exists())
            self.assertEqual(journal.list_sessions(), [])
            self.assertEqual(journal.list_portfolios(), [])
            self.assertEqual(journal.list_trades(), [])
            self.assertEqual(journal.list_fills(), [])
            self.assertEqual(journal.list_signals(), [])
            self.assertEqual(journal.list_rejections(), [])
            self.assertEqual(journal.rejection_summary(),
                             {"total": 0, "by_category": {}, "by_strategy": {},
                              "top_reasons": []})
            self.assertEqual(journal.equity_history(), {"session_id": None, "portfolios": {}})
            self.assertEqual(journal.market_data_health()["counts"], {
                "symbols": 0, "with_bars": 0, "with_errors": 0,
                "cache_written": False, "holdout_touched": False,
            })
            self.assertIsNone(journal.get_report())
            self.assertIsNone(journal.get_session())
            self.assertIsNone(journal.get_trade("missing-key"))
            self.assertEqual(journal.list_exports(), [])
            self.assertIsNone(journal.get_export("missing-export"))
            with self.assertRaises(sqlite3.OperationalError):
                with journal.connect(read_only=True):
                    pass

    def test_exports_are_recorded_listed_and_persisted_after_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            journal = ResearchJournal(root / "research.sqlite3")
            record = {
                "export_id": "export-1",
                "session_id": "sess-1",
                "generated_at": "2026-12-16T01:00:00+00:00",
                "session_date": "2026-12-15",
                "classification": "synthetic_paper",
                "completion_status": "complete",
                "report_sha256": "abc123",
                "json_path": str(root / "reports" / "sess-1" / "export-1" / "report.json"),
                "csv_path": str(root / "reports" / "sess-1" / "export-1" / "report.csv"),
                "html_path": str(root / "reports" / "sess-1" / "export-1" / "report.html"),
                "sections": 15,
                "formats": "json,csv,html",
            }
            journal.record_export(record)
            second = dict(record, export_id="export-2",
                          generated_at="2026-12-16T01:05:00+00:00",
                          session_id="sess-2")
            journal.record_export(second)
            with self.assertRaises(sqlite3.IntegrityError):
                journal.record_export(record)  # never overwrites an existing export

            reopened = ResearchJournal(root / "research.sqlite3")
            listed = reopened.list_exports()
            self.assertEqual([row["export_id"] for row in listed],
                             ["export-2", "export-1"])
            self.assertEqual(len(reopened.list_exports("sess-1")), 1)
            stored = reopened.get_export("export-1")
            self.assertEqual(stored["sections"], 15)
            self.assertEqual(stored["formats"], "json,csv,html")
            self.assertEqual(stored["json_path"], record["json_path"])
            self.assertIsNone(reopened.get_export("unknown"))

    def test_schema_stores_no_credentials_or_order_identifiers(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = ResearchJournal(Path(folder) / "research.sqlite3")
            journal.record_report(sample_report(), session_id="sess-schema")
            with journal.connect(read_only=True) as db:
                tables = {row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )}
                self.assertTrue({
                    "research_sessions", "research_portfolios", "research_trades",
                    "research_fills", "research_signals", "research_rejections",
                    "research_equity", "research_market_data",
                    "morning_report_exports", "research_reports_seen",
                } <= tables)
                for table in tables:
                    columns = {row["name"] for row in db.execute(f"PRAGMA table_info({table})")}
                    for forbidden in ("password", "access_token", "consumer_key",
                                      "totp", "order_id", "broker_order_id"):
                        self.assertNotIn(forbidden, columns, f"{table}.{forbidden}")
                stored = db.execute(
                    "SELECT report_json, provenance_json FROM research_sessions"
                ).fetchone()
                self.assertIn('"mode": "PAPER ONLY"', stored["report_json"])
                self.assertNotIn("neo_api", stored["report_json"].lower())


if __name__ == "__main__":
    unittest.main()
