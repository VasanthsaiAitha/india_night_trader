import tempfile
import unittest
from pathlib import Path

from night_trader import ROOT, IST, timestamp
from opening_range import replay


class OpeningRangeTests(unittest.TestCase):
    def test_breakout_enters_next_minute_and_other_symbols_skip(self):
        with tempfile.TemporaryDirectory() as folder:
            report = replay(ROOT / "data/opening_range_candles.jsonl", Path(folder) / "demo")
        self.assertEqual(report["starting_cash"], 20000)
        self.assertEqual([(fill["symbol"], fill["side"]) for fill in report["fills"]],
                         [("TRIDENT", "BUY"), ("TRIDENT", "SELL")])
        entry = report["fills"][0]
        self.assertEqual(timestamp(entry["at"]).astimezone(IST).strftime("%H:%M"), "09:32")
        self.assertLess(entry["price"], 2500)
        self.assertGreater(entry["qty"], 0)
        self.assertLessEqual(entry["price"] * entry["qty"] + entry["fee"], 20000)
        self.assertEqual(report["state"]["positions"], {})
        decisions = {(event["symbol"], event["detail"]) for event in report["events"] if event["kind"] == "STRATEGY"}
        self.assertIn(("YESBANK", "Skipped: next open did not meet the entry price, timing, or risk limits"), decisions)
        self.assertIn(("HCC", "Skipped: no confirmed breakout before the entry cutoff"), decisions)

    def test_price_cap_can_produce_a_zero_trade_session(self):
        with tempfile.TemporaryDirectory() as folder:
            report = replay(ROOT / "data/opening_range_candles.jsonl", Path(folder) / "demo", cap="24.27")
        self.assertEqual(report["fills"], [])
        self.assertEqual(report["equity"], report["starting_cash"])
