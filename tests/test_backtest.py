import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounting import estimate_charges
from backtest import Backtester, DEFAULT_HOLDOUT_FROM, Fill
from market_data_cache import Candle
from night_trader import paise
from strategy import OpeningRangeStrategy


def ts(year, month, day, hour=0, minute=0, second=0):
    return datetime(year, month, day, hour, minute, second, tzinfo=timezone.utc)


def make_daily_candles(base, count, symbol="REL-EQ", token="12345", start_price=24.0):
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


class FakeCache:
    """Minimal cache substitute preloaded with daily candles per symbol."""

    def __init__(self, candles_by_symbol):
        self._candles = candles_by_symbol

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.base = date(2026, 12, 18)
        self.instruments = {
            "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
        }

    def test_holdout_default_is_dec_4_2026(self):
        self.assertEqual(DEFAULT_HOLDOUT_FROM, date(2026, 12, 4))

    def test_holdout_excludes_dates(self):
        # Build 40 daily candles ending Dec 18; holdout from Dec 10 onward.
        candles = make_daily_candles(self.base, 40)
        cache = FakeCache({"REL-EQ": candles})
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        holdout_from=date(2026, 12, 10),
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0)
        result = bt.run(from_date=self.base - timedelta(days=50), to_date=self.base)
        # No test dates on/after Dec 10 should be in the equity curve.
        tested_dates = [p["date"] for p in result.equity_curve]
        for d in tested_dates:
            self.assertLess(d, date(2026, 12, 10))

    def test_no_fills_when_no_signal(self):
        # Flat candles: no breakout -> no fills.
        candles = [
            Candle("REL-EQ", "1", ts(2026, 12, i), date(2026, 12, i),
                   paise(24.0), paise(24.1), paise(23.9), paise(24.0), 100000)
            for i in range(1, 31)
        ]
        cache = FakeCache({"REL-EQ": candles})
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        holdout_from=date(2026, 12, 20))
        result = bt.run(from_date=self.base - timedelta(days=10), to_date=self.base)
        self.assertEqual(result.trades, 0)
        self.assertEqual(result.fills, [])

    def test_entry_and_exit_with_stop_independently_priced_fees(self):
        # Build candles: 15-day opening range, then a breakout (BUY) day, then a
        # stop-hit day.
        base = self.base
        days = []
        day = base
        while len(days) < 18:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        # Days 0-14: opening range. Flat range high 24.50, low 23.90, midpoint 24.20.
        candles = []
        for i, d in enumerate(days[:15]):
            candles.append(Candle("REL-EQ", "1", ts(d.year, d.month, d.day), d,
                                  paise(24.40), paise(24.50), paise(23.90),
                                  paise(24.45), 100000))

        # Day 15 (index 15): breakout BUY - close above range high 24.50.
        signal_day = days[15]
        candles.append(Candle("REL-EQ", "1", ts(signal_day.year, signal_day.month,
                                                  signal_day.day), signal_day,
                              paise(24.55), paise(24.70), paise(24.50),
                              paise(24.60), 150000))

        # Day 16 (index 16): stop hit - low below stop 24.20.
        exit_day = days[16]
        candles.append(Candle("REL-EQ", "1", ts(exit_day.year, exit_day.month,
                                                  exit_day.day), exit_day,
                              paise(24.30), paise(24.40), paise(24.10),
                              paise(24.15), 160000))

        cache = FakeCache({"REL-EQ": candles})
        strategy = OpeningRangeStrategy(opening_minutes=15, target_multiplier=2.0)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0,
                        slippage_bps=0,
                        holdout_from=date(2026, 12, 20))  # after the test dates
        result = bt.run(from_date=days[0], to_date=exit_day)

        # Expect exactly 2 fills: entry (BUY) and exit (SELL at stop).
        buys = [f for f in result.fills if f.side == "BUY"]
        sells = [f for f in result.fills if f.side == "SELL"]
        self.assertEqual(len(buys), 1, f"expected 1 buy, got {len(buys)}: {result.fills}")
        self.assertEqual(len(sells), 1, f"expected 1 sell, got {len(sells)}: {result.fills}")

        buy = buys[0]
        sell = sells[0]
        self.assertEqual(buy.exit_reason, "entry")
        self.assertEqual(sell.exit_reason, "stop")

        # Entry at signal close 24.60, no slippage.
        self.assertEqual(buy.price_paise, paise(24.60))
        self.assertGreater(buy.quantity, 0)
        # Quantity is risk/size-limited (risk 0.40 INR/share, budget 500 INR,
        # position cap 10000 INR); exact value depends on sizing caps.

        # Entry fee independently calculated.
        expected_entry_fee = paise(estimate_charges("MIS", "B", buy.price_paise / 100.0,
                                                    buy.quantity)["total"])
        self.assertEqual(buy.fee_paise >= expected_entry_fee, True,
                         f"entry fee {buy.fee_paise} < expected {expected_entry_fee}")
        # fee_paise includes entry+exit for the fill; for the entry fill it's entry only?
        # In this implementation fee_paise on entry fill = entry fee only (exit fee added at exit fill).
        self.assertEqual(buy.fee_paise, expected_entry_fee)

        # Exit at stop 24.20 (midpoint). Gap: open 24.30 > stop 24.20, so no gap through stop;
        # low 24.10 <= stop 24.20 -> exit at stop 24.20.
        self.assertEqual(sell.price_paise, paise(24.20))
        expected_exit_fee = paise(estimate_charges("MIS", "S", sell.price_paise / 100.0,
                                                   sell.quantity)["total"])
        self.assertEqual(sell.fee_paise, expected_exit_fee)

        # P&L: quantity * (exit - entry) - fees.
        expected_pnl = (sell.quantity * (sell.price_paise - buy.price_paise)
                        - buy.fee_paise - sell.fee_paise)
        self.assertEqual(sell.pnl_paise, expected_pnl)

    def test_zero_quantity_rejected(self):
        # Insufficient equity for even one share -> quantity 0 -> rejected.
        candles = make_daily_candles(self.base, 40)
        cache = FakeCache({"REL-EQ": candles})
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=1.0,  # 100 paise, below one share price
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0,
                        holdout_from=date(2026, 12, 20))
        result = bt.run(from_date=self.base - timedelta(days=10), to_date=self.base)
        self.assertEqual(result.trades, 0)

    def test_fill_dataclass(self):
        f = Fill(trade_date=self.base, symbol="REL-EQ", side="BUY",
                 quantity=1, price_paise=2400, fee_paise=10, pnl_paise=50,
                 reason="breakout", strategy="opening_range",
                 signal_confidence=0.7, exit_reason="entry")
        self.assertEqual(f.symbol, "REL-EQ")
        self.assertEqual(f.exit_reason, "entry")

    def test_default_holdout_applied(self):
        candles = make_daily_candles(self.base, 40)
        cache = FakeCache({"REL-EQ": candles})
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0)
        result = bt.run(from_date=self.base - timedelta(days=50), to_date=self.base)
        self.assertEqual(result.holdout_from, DEFAULT_HOLDOUT_FROM)
        tested_dates = [p["date"] for p in result.equity_curve]
        for d in tested_dates:
            self.assertLess(d, DEFAULT_HOLDOUT_FROM)


if __name__ == "__main__":
    unittest.main()
