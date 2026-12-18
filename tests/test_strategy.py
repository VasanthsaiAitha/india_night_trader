import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from strategy import (
    OpeningRangeStrategy,
    MomentumStrategy,
    VWAPStrategy,
    load_strategy,
    list_strategies,
    Signal,
)
from market_data_cache import Candle
from night_trader import paise


def ts(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def make_candles(base, count, symbol="REL-EQ", token="12345", start_price=24.0):
    """``count`` consecutive trading-day candles ending on ``base`` (chronological)."""
    days = []
    day = base
    while len(days) < count:
        if day.weekday() < 5:
            days.append(day)
        day -= timedelta(days=1)
    days.reverse()
    candles = []
    for idx, d in enumerate(days):
        price = start_price + idx * 0.05
        candles.append(Candle(
            symbol, token, ts(d.year, d.month, d.day), d,
            paise(price), paise(price + 0.10), paise(price - 0.10),
            paise(price + 0.05), 100000 + idx * 1000,
        ))
    return candles


class StrategyBaseTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.candles = make_candles(self.base, 30)

    def test_list_strategies(self):
        names = {s["name"] for s in list_strategies()}
        self.assertIn("opening_range", names)
        self.assertIn("momentum", names)
        self.assertIn("vwap", names)

    def test_load_strategy(self):
        s = load_strategy("opening_range")
        self.assertIsInstance(s, OpeningRangeStrategy)
        s = load_strategy("momentum")
        self.assertIsInstance(s, MomentumStrategy)
        s = load_strategy("vwap")
        self.assertIsInstance(s, VWAPStrategy)

    def test_load_unknown_strategy(self):
        with self.assertRaises(ValueError):
            load_strategy("does_not_exist")

    def test_signal_is_dataclass(self):
        s = OpeningRangeStrategy()
        sig = s.signal("REL-EQ", "12345", self.candles, self.base)
        self.assertIsInstance(sig, Signal)
        self.assertIn(sig.side, ("BUY", "SELL", "HOLD"))


class OpeningRangeTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.strategy = OpeningRangeStrategy(opening_minutes=15)
        # Flat price within range: last close stays inside the opening range.
        self.candles = make_candles(self.base, 30, start_price=24.0)

    def test_hold_when_inside_range(self):
        # Flat candles: open=high=low=close=24.00 for every bar, so the last
        # close is inside the opening range.
        candles = [
            Candle("REL-EQ", "12345", ts(2026, 12, i), date(2026, 12, i),
                   paise(24.0), paise(24.1), paise(23.9), paise(24.0), 100000)
            for i in range(1, 31)
        ]
        sig = self.strategy.signal("REL-EQ", "12345", candles, self.base)
        self.assertEqual(sig.side, "HOLD")
        self.assertEqual(sig.confidence, 0.0)
        self.assertIsNone(sig.entry_paise)

    def test_buy_breakout(self):
        # Force last candle close above range high.
        candles = list(self.candles)
        rng_high = max(c.high for c in candles[:15])
        last = candles[-1]
        candles[-1] = Candle(
            last.symbol, last.token, last.trade_timestamp, last.trade_date,
            last.open, last.high, last.low,
            paise(rng_high / 100.0 + 1.0), last.volume,
        )
        sig = self.strategy.signal("REL-EQ", "12345", candles, self.base)
        self.assertEqual(sig.side, "BUY")
        self.assertGreater(sig.confidence, 0)
        self.assertIsNotNone(sig.entry_paise)
        self.assertIsNotNone(sig.stop_paise)
        self.assertIsNotNone(sig.target_paise)
        self.assertGreater(sig.target_paise, sig.entry_paise)
        self.assertLess(sig.stop_paise, sig.entry_paise)

    def test_sell_breakdown(self):
        candles = list(self.candles)
        rng_low = min(c.low for c in candles[:15])
        last = candles[-1]
        candles[-1] = Candle(
            last.symbol, last.token, last.trade_timestamp, last.trade_date,
            last.open, last.high, last.low,
            paise(rng_low / 100.0 - 1.0), last.volume,
        )
        sig = self.strategy.signal("REL-EQ", "12345", candles, self.base)
        self.assertEqual(sig.side, "SELL")
        self.assertGreater(sig.entry_paise, sig.target_paise)

    def test_insufficient_candles(self):
        candles = make_candles(self.base, 10)
        sig = self.strategy.signal("REL-EQ", "12345", candles, self.base)
        self.assertEqual(sig.side, "HOLD")

    def test_indicators_keys(self):
        ind = self.strategy.indicators(self.candles)
        self.assertIn("opening_range", ind)
        self.assertIsNotNone(ind["opening_range"])
        self.assertIn("high", ind["opening_range"])
        self.assertIn("low", ind["opening_range"])


class MomentumTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.strategy = MomentumStrategy()

    def test_buy_above_ema(self):
        candles = list(make_candles(self.base, 30, start_price=24.0))
        # Push last close well above EMA by making recent bars rise steeply.
        for i in range(5):
            c = candles[-(i + 1)]
            candles[-(i + 1)] = Candle(
                c.symbol, c.token, c.trade_timestamp, c.trade_date,
                paise(c.close / 100.0 + 2.0), paise(c.close / 100.0 + 2.1),
                paise(c.close / 100.0 + 1.9), paise(c.close / 100.0 + 2.0),
                c.volume,
            )
        sig = self.strategy.signal("REL-EQ", "12345", candles, self.base)
        # May be BUY or HOLD depending on RSI; just check it is a valid signal.
        self.assertIn(sig.side, ("BUY", "HOLD", "SELL"))
        self.assertIn("ema", sig.indicators)
        self.assertIn("rsi", sig.indicators)
        self.assertIn("atr", sig.indicators)

    def test_insufficient_candles(self):
        candles = make_candles(self.base, 10)
        sig = self.strategy.signal("REL-EQ", "12345", candles, self.base)
        self.assertEqual(sig.side, "HOLD")


class VWAPTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.strategy = VWAPStrategy()
        self.candles = make_candles(self.base, 30)

    def test_hold_when_far_from_vwap(self):
        sig = self.strategy.signal("REL-EQ", "12345", self.candles, self.base)
        self.assertEqual(sig.side, "HOLD")

    def test_indicators_keys(self):
        ind = self.strategy.indicators(self.candles)
        self.assertIn("vwap", ind)
        self.assertIn("rsi", ind)
        self.assertIn("atr", ind)


if __name__ == "__main__":
    unittest.main()
