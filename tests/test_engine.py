import copy
import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from night_trader import PaperEngine, ROOT, main, paise, timestamp


def settings():
    config = json.loads((ROOT / "config.example.json").read_text())
    config["rules"] = {"DEMO_A": config["rules"]["DEMO_A"]}
    return config


def snapshot(identifier="one", at="2026-12-02T09:15:00+05:30", bid=99.7, ask=99.8,
             size=1000, quote_at=None):
    return {"id": identifier, "observed_at": at, "quotes": [
        {"symbol": "DEMO_A", "timestamp": quote_at or at,
         "bid": bid, "ask": ask, "bid_size": size, "ask_size": size}]}


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "state.db"
        self.config = settings()
        self.engine = PaperEngine(self.config, self.path)

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def feed(self, item, **kwargs):
        return self.engine.process(item, timestamp(item["observed_at"]), **kwargs)

    def fills(self):
        return self.engine.report_data()["fills"]

    def test_live_mode_cannot_be_enabled(self):
        config = settings()
        config["mode"] = "live"
        with self.assertRaisesRegex(ValueError, "Only paper"):
            PaperEngine(config, Path(self.temp.name) / "other.db")

    def test_money_rejects_nan_and_infinity(self):
        for value in (float("nan"), float("inf"), -10):
            with self.assertRaises(ValueError):
                paise(value)

    def test_duplicate_after_restart_cannot_create_second_buy(self):
        item = snapshot()
        self.assertEqual(self.feed(item), "processed")
        first = copy.deepcopy(self.engine.state())
        self.engine.close()
        self.engine = PaperEngine(self.config, self.path)
        self.assertEqual(self.feed(item), "duplicate")
        self.assertEqual(self.engine.state(), first)
        self.assertEqual(len(self.fills()), 1)

    def test_snapshot_id_reuse_with_changed_content_blocked(self):
        self.feed(snapshot())
        self.assertEqual(self.feed(snapshot(bid=99.6)), "blocked")
        self.assertEqual(len(self.fills()), 1)

    def test_config_change_does_not_reset_risk_in_same_database(self):
        self.feed(snapshot())
        modified = copy.deepcopy(self.config)
        modified["daily_loss_inr"] = 900
        with self.assertRaisesRegex(ValueError, "Configuration changed"):
            PaperEngine(modified, self.path)

    def test_unlisted_date_and_outside_session_do_not_trade(self):
        for index, at in enumerate(("2026-12-03T09:15:00+05:30", "2026-12-02T08:15:00+05:30",
                                     "2026-12-02T15:15:00+05:30")):
            self.assertEqual(self.feed(snapshot(str(index), at)), "blocked")
        self.assertEqual(self.fills(), [])

    def test_stale_and_future_data_never_fill(self):
        now = timestamp("2026-12-02T09:15:00+05:30")
        for at in ("2026-12-02T09:13:00+05:30", "2026-12-02T09:16:00+05:30"):
            self.assertEqual(self.engine.process(snapshot(at=at), now), "blocked")
        self.assertEqual(self.fills(), [])

    def test_naive_time_and_missing_prices_block(self):
        item = snapshot()
        item["quotes"][0]["timestamp"] = "2026-12-02T09:15:00"
        self.assertEqual(self.feed(item), "blocked")
        item = snapshot()
        item["quotes"] = []
        self.assertEqual(self.feed(item), "blocked")
        self.assertEqual(self.fills(), [])

    def test_repeat_quote_timestamp_cannot_reuse_liquidity(self):
        self.feed(snapshot(size=1))
        repeated = snapshot("two", "2026-12-02T09:15:10+05:30", bid=106, ask=106.1,
                            quote_at="2026-12-02T09:15:00+05:30")
        self.assertEqual(self.feed(repeated), "blocked")
        self.assertEqual(len(self.fills()), 1)

    def test_slippage_respects_buy_limit(self):
        self.feed(snapshot(bid=99.99, ask=100))
        self.assertEqual(self.fills(), [])

    def test_spread_filter_prevents_new_entry(self):
        self.feed(snapshot(bid=95, ask=99.8))
        self.assertEqual(self.fills(), [])

    def test_cash_notional_and_planned_risk_limits(self):
        self.feed(snapshot())
        state = self.engine.state()
        fill = self.fills()[0]
        self.assertGreaterEqual(state["cash"], 0)
        self.assertLessEqual(fill["price"] * fill["qty"], paise(self.config["max_position_inr"]))
        self.assertLessEqual(state["daily"]["reserved_risk"], paise(self.config["risk_per_entry_inr"]))

    def test_gap_stop_does_not_pretend_to_fill_at_stop_price(self):
        self.feed(snapshot())
        self.feed(snapshot("gap", "2026-12-02T09:20:00+05:30", bid=90, ask=90.1))
        sell = self.fills()[-1]
        self.assertEqual(sell["side"], "SELL")
        self.assertLess(sell["price"], paise(97))
        self.assertLess(sell["pnl"], -paise(self.config["risk_per_entry_inr"]))

    def test_daily_loss_halt_persists_even_when_quotes_recover(self):
        self.feed(snapshot())
        self.feed(snapshot("crash", "2026-12-02T09:20:00+05:30", bid=85, ask=85.1))
        self.assertTrue(self.engine.state()["daily"]["halted"])
        self.feed(snapshot("recovery", "2026-12-02T09:30:00+05:30"))
        self.assertTrue(self.engine.state()["daily"]["halted"])
        self.assertEqual(sum(f["side"] == "BUY" for f in self.fills()), 1)

    def test_partial_exits_preserve_cost_and_cash_accounting(self):
        self.feed(snapshot())
        original = self.engine.state()["positions"]["DEMO_A"]["qty"]
        self.feed(snapshot("partial", "2026-12-02T09:20:00+05:30", bid=105, ask=105.1, size=3))
        self.assertEqual(self.engine.state()["positions"]["DEMO_A"]["qty"], original - 3)
        self.feed(snapshot("finish", "2026-12-02T09:21:00+05:30", bid=105, ask=105.1))
        state = self.engine.state()
        self.assertEqual(state["positions"], {})
        self.assertEqual(state["cash"] - paise(self.config["starting_cash_inr"]), state["realized"])
        self.assertEqual(sum(f["qty"] for f in self.fills() if f["side"] == "SELL"), original)

    def test_zero_exit_liquidity_keeps_position_visible(self):
        self.feed(snapshot())
        self.feed(snapshot("no-bid", "2026-12-02T15:10:00+05:30", bid=99, ask=99.1, size=0))
        self.assertIn("DEMO_A", self.engine.state()["positions"])
        self.assertEqual(len(self.fills()), 1)

    def test_pause_blocks_entries_but_allows_exits(self):
        self.feed(snapshot(), pause_entries=True)
        self.assertEqual(self.fills(), [])
        self.feed(snapshot("enter", "2026-12-02T09:16:00+05:30"))
        self.feed(snapshot("exit", "2026-12-02T09:17:00+05:30", bid=96, ask=96.1), pause_entries=True)
        self.assertEqual([f["side"] for f in self.fills()], ["BUY", "SELL"])

    def test_report_payload_does_not_allow_script_injection(self):
        self.engine.record_problem("</script><script>alert('bad')</script>")
        self.engine.report(Path(self.temp.name))
        document = (Path(self.temp.name) / "report.html").read_text()
        self.assertNotIn("</script><script>alert('bad')", document)
        self.assertIn("\\u003c/script", document)

    def test_failed_fill_transaction_can_retry_without_losing_cash(self):
        before = self.engine.state()
        self.engine.db.execute("CREATE TRIGGER fail_fill BEFORE INSERT ON fills BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.feed(snapshot())
        self.assertEqual(self.engine.state(), before)
        self.assertEqual(self.engine.db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0], 0)
        self.engine.db.execute("DROP TRIGGER fail_fill")
        self.assertEqual(self.feed(snapshot()), "processed")
        self.assertEqual(len(self.fills()), 1)

    def test_watch_reads_file_and_saves_unclosed_position(self):
        folder = Path(self.temp.name)
        configuration, feed = folder / "config.json", folder / "latest.json"
        configuration.write_text(json.dumps(self.config))
        feed.write_text(json.dumps(snapshot()))
        current = timestamp("2026-12-02T09:15:00+05:30")
        output = folder / "watch_output"
        with patch("night_trader.datetime") as date_mock, patch("night_trader.time.monotonic", side_effect=[0, 0, 0.1, 2]), patch("night_trader.time.sleep"), contextlib.redirect_stdout(io.StringIO()):
            from datetime import datetime
            date_mock.now.return_value = current
            date_mock.strptime.side_effect = datetime.strptime
            date_mock.fromisoformat.side_effect = datetime.fromisoformat
            self.assertEqual(main(["watch", "--config", str(configuration), "--input", str(feed),
                                   "--output", str(output), "--duration-seconds", "1"]), 0)
        report = json.loads((output / "report.json").read_text())
        self.assertEqual(len(report["fills"]), 1)
        self.assertIn("DEMO_A", report["state"]["positions"])


if __name__ == "__main__":
    unittest.main()
