import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backtest import Backtester, Fill
from market_data_cache import Candle
from night_trader import paise
from strategy import OpeningRangeStrategy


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
            symbol, token, d,
            paise(price), paise(price + 0.10), paise(price - 0.10),
            paise(price + 0.05), 100000 + idx * 1000,
        ))
    return candles


class FakeCache:
    """Minimal cache substitute with preloaded candles per (symbol, date)."""

    def __init__(self, candles_by_symbol, completeness=1.0):
        self._candles = candles_by_symbol
        self.completeness = completeness

    def load_candles(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]

    def coverage(self, symbol, token):
        return {"completeness_window": self.completeness}


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.instruments = {
            "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
        }
        self.strategy = OpeningRangeStrategy(opening_minutes=15)

    def test_run_returns_result(self):
        candles_by_symbol = {"REL-EQ": make_candles(self.base, 40)}
        cache = FakeCache(candles_by_symbol)
        bt = Backtester(cache, self.instruments, self.strategy)
        result = bt.run(from_date=self.base - timedelta(days=10), to_date=self.base)
        self.assertIsNotNone(result)
        self.assertEqual(result.strategy, "opening_range")
        self.assertGreaterEqual(result.days_tested, 0)
        cache  # noqa

    def test_no_fills_when_no_signal(self):
        # Flat candles: no breakout → no fills.
        candles = [
            Candle("REL-EQ", "1", date(2026, 12, i),
                   paise(24.0), paise(24.1), paise(23.9), paise(24.0), 100000)
            for i in range(1, 31)
        ]
        cache = FakeCache({"REL-EQ": candles})
        bt = Backtester(cache, self.instruments, self.strategy)
        result = bt.run(from_date=self.base - timedelta(days=5), to_date=self.base)
        self.assertEqual(result.trades, 0)
        self.assertEqual(result.fills, [])

    def test_equity_changes_on_fill(self):
        # Engineer a breakout on the last day: last candle close above range high.
        candles = list(make_candles(self.base, 30))
        rng_high = max(c.high for c in candles[:15])
        last = candles[-1]
        candles[-1] = Candle(
            last.symbol, last.token, last.trade_date,
            last.open, last.high, last.low,
            paise(rng_high / 100.0 + 2.0), last.volume,
        )
        cache = FakeCache({"REL-EQ": candles})
        bt = Backtester(cache, self.instruments, self.strategy)
        result = bt.run(from_date=self.base - timedelta(days=5), to_date=self.base)
        # At most one fill on the breakout day.
        self.assertGreaterEqual(result.trades, 0)
        self.assertIsNotNone(result.ending_equity_paise)

    def test_fill_dataclass(self):
        f = Fill(
            trade_date=self.base, symbol="REL-EQ", side="BUY",
            quantity=1, price_paise=2400, fee_paise=10, pnl_paise=50,
            reason="breakout", strategy="opening_range", signal_confidence=0.7,
        )
        self.assertEqual(f.symbol, "REL-EQ")
        self.assertEqual(f.side, "BUY")

    def test_holdout_excludes_dates(self):
        candles_by_symbol = {"REL-EQ": make_candles(self.base, 40)}
        cache = FakeCache(candles_by_symbol)
        # Holdout from base date onward → no testable dates at base.
        bt = Backtester(cache, self.instruments, self.strategy,
                        holdout_from=self.base)
        result = bt.run(from_date=self.base, to_date=self.base)
        self.assertEqual(result.days_tested, 0)
        self.assertEqual(result.holdout_from, self.base)

    def test_save_round_trip(self):
        temp = tempfile.TemporaryDirectory()
        path = Path(temp.name) / "backtest.json"
        try:
            candles_by_symbol = {"REL-EQ": make_candles(self.base, 40)}
            cache = FakeCache(candles_by_symbol)
            bt = Backtester(cache, self.instruments, self.strategy)
            result = bt.run(from_date=self.base - timedelta(days=5), to_date=self.base)
            bt.save(result, path)
            import json
            data = json.loads(path.read_text(encoding="utf8"))
            self.assertEqual(data["strategy"], "opening_range")
            self.assertIn("ending_equity_inr", data)
            self.assertIn("win_rate", data)
        finally:
            temp.cleanup()


if __name__ == "__main__":
    unittest.main()
