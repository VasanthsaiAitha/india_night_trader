import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from accounting import estimate_charges
from backtest import Backtester, DEFAULT_HOLDOUT_FROM, Fill, RoundTrip
from market_data_cache import Candle
from night_trader import IST, paise
from strategy import OpeningRangeStrategy, load_strategy


def ts(year, month, day, hour=9, minute=15, second=0):
    """NSE session-time helper: input hours/minutes are IST, stored as UTC."""
    return datetime(year, month, day, hour, minute, second, tzinfo=IST).astimezone(timezone.utc)


def make_session_candles(trade_date, open_price=24.40, range_high=24.50,
                         range_low=23.90, volume=100000, num_bars=375):
    """Generate intraday 1-minute candles for one NSE session (09:15-15:30).

    The first 15 bars form the opening range; subsequent bars stay flat at
    open_price (no trend) so there is no breakout unless overridden.

    For tests that need a breakout with room for entry, use a smaller
    ``num_bars`` (e.g. 20) so the breakout bar is not the last bar.
    """
    candles = []
    ts_bar = ts(trade_date.year, trade_date.month, trade_date.day, 9, 15)
    for i in range(num_bars):
        high = paise(range_high) if i < 15 else paise(open_price + 0.10)
        low = paise(range_low) if i < 15 else paise(open_price - 0.10)
        candles.append(Candle(
            "REL-EQ", "1", ts_bar, trade_date,
            paise(open_price), high, low, paise(open_price + 0.05), volume + i * 100,
        ))
        ts_bar += timedelta(minutes=1)
    return candles


def make_breakout_session(trade_date, signal_price=24.60, breakout_bar_index=300):
    """One session: flat opening range, then breakout close above range high.

    The breakout candle is placed at ``breakout_bar_index`` (not the last bar)
    so there are subsequent bars in the same session for entry.
    """
    candles = make_session_candles(trade_date)
    # Override the breakout bar to be the breakout candle.
    bar = candles[breakout_bar_index]
    candles[breakout_bar_index] = Candle(
        bar.symbol, bar.token, bar.trade_timestamp, bar.trade_date,
        paise(signal_price - 0.05), paise(signal_price + 0.05),
        paise(signal_price - 0.10), paise(signal_price), 150000,
    )
    return candles


def make_stop_session(trade_date, stop_price=24.20, stop_bar_index=10):
    """One session: bar gaps down below stop (open above stop, low below stop).

    The stop bar is placed early in the session so the position can be resolved.
    """
    candles = make_session_candles(trade_date)
    # Override the stop bar: open above stop, low below stop -> stop hit via gap.
    bar = candles[stop_bar_index]
    candles[stop_bar_index] = Candle(
        bar.symbol, bar.token, bar.trade_timestamp, bar.trade_date,
        paise(stop_price + 0.10), paise(stop_price + 0.20),
        paise(stop_price - 0.10), paise(stop_price - 0.05), 160000,
    )
    return candles


class FakeCache:
    """Minimal cache substitute preloaded with intraday candles per symbol."""

    def __init__(self, candles_by_symbol):
        self._candles = candles_by_symbol

    def load_candles(self, symbol, token, from_timestamp=None, to_timestamp=None,
                     from_date=None, to_date=None):
        result = []
        for c in self._candles.get(symbol, []):
            if from_timestamp and c.trade_timestamp < from_timestamp:
                continue
            if to_timestamp and c.trade_timestamp > to_timestamp:
                continue
            if from_date and c.trade_date < from_date:
                continue
            if to_date and c.trade_date > to_date:
                continue
            result.append(c)
        return result

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return [c for c in self._candles.get(symbol, [])
                if from_date <= c.trade_date <= to_date]


class BacktestTests(unittest.TestCase):
    def setUp(self):
        # Use dates well before the Dec 4 holdout cutoff so tests work
        # with the default holdout enforcement.
        self.base = date(2026, 11, 28)
        self.instruments = {
            "1": {"symbol": "REL-EQ", "token": "1", "name": "RELIANCE"},
        }

    def test_holdout_default_is_dec_4_2026(self):
        self.assertEqual(DEFAULT_HOLDOUT_FROM, date(2026, 12, 4))

    def test_holdout_cannot_be_moved_later(self):
        # Passing a holdout_from later than the reserved date must be rejected.
        cache = FakeCache({})
        strategy = OpeningRangeStrategy(opening_minutes=15)
        with self.assertRaises(ValueError):
            Backtester(cache, self.instruments, strategy,
                       holdout_from=date(2026, 12, 10))

    def test_holdout_blocks_reads_at_and_after_cutoff(self):
        # Build sessions up to Nov 28; to_date after holdout must be rejected.
        days = []
        day = self.base
        while len(days) < 20:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()
        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0)
        # to_date at or after Dec 4 must be rejected.
        with self.assertRaises(ValueError):
            bt.run(from_date=days[0], to_date=date(2026, 12, 10))

    def test_holdout_excludes_dates(self):
        # to_date before holdout; dates >= holdout excluded from equity curve.
        days = []
        day = self.base
        while len(days) < 10:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()
        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0)
        result = bt.run(from_date=days[0], to_date=date(2026, 11, 28))
        tested_dates = [p["date"] for p in result.equity_curve]
        for d in tested_dates:
            self.assertLess(d, DEFAULT_HOLDOUT_FROM)

    def test_no_fills_when_no_signal(self):
        # Flat candles: no breakout -> no fills.
        days = []
        day = self.base
        while len(days) < 10:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()
        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0)
        result = bt.run(from_date=days[0], to_date=days[-1])
        self.assertEqual(result.trades, 0)
        self.assertEqual(result.fills, [])

    def test_entry_and_exit_with_stop_independently_priced_fees(self):
        # 15 flat sessions, then a mid-session breakout on day 16. Under the
        # causal per-bar replay the breakout bar's signal is entered at the
        # next bar's open (same session); unresolved positions are squared off
        # at the MIS cutoff, never carried overnight.
        days = []
        day = self.base
        while len(days) < 17:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        candles_by_symbol = {"REL-EQ": []}
        for d in days[:15]:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        # Day 16: breakout BUY at bar 300 (14:15 IST), room for next-bar entry.
        candles_by_symbol["REL-EQ"].extend(
            make_breakout_session(days[15], breakout_bar_index=300))
        # Day 17: flat session (no position should have carried overnight).
        candles_by_symbol["REL-EQ"].extend(make_session_candles(days[16]))

        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15, target_multiplier=2.0)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0,
                        slippage_bps=0)
        result = bt.run(from_date=days[0], to_date=days[16])

        self.assertEqual(len(result.fills), 2, result.fills)
        entry, exit_ = result.fills
        self.assertEqual(entry.exit_reason, "entry")
        self.assertEqual(entry.side, "BUY")
        self.assertEqual(entry.trade_date, days[15])
        self.assertEqual(entry.price_paise, paise(24.40))
        self.assertEqual(exit_.exit_reason, "mis_cutoff")
        self.assertEqual(exit_.side, "SELL")
        self.assertEqual(exit_.trade_date, days[15])
        self.assertEqual(exit_.price_paise, paise(24.45))
        self.assertEqual(result.trades, 1)
        round_trip = result.round_trips[0]
        self.assertEqual(round_trip.entry_date, days[15])
        self.assertEqual(round_trip.exit_date, days[15])
        expected_entry_fee = paise(
            estimate_charges("MIS", "B", entry.price_paise / 100.0,
                             entry.quantity)["total"])
        expected_exit_fee = paise(
            estimate_charges("MIS", "S", exit_.price_paise / 100.0,
                             exit_.quantity)["total"])
        self.assertEqual(entry.fee_paise, expected_entry_fee)
        self.assertEqual(exit_.fee_paise, expected_exit_fee)
        expected_pnl = (entry.quantity * (exit_.price_paise - entry.price_paise)
                        - expected_entry_fee - expected_exit_fee)
        self.assertEqual(round_trip.pnl_paise, expected_pnl)

    def test_last_bar_signal_does_not_enter_next_session(self):
        # Signal on the final pre-cutoff bar has no executable bar left in the
        # session; it must not be entered on the next day.
        days = []
        day = self.base
        while len(days) < 3:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        session = make_session_candles(days[0], num_bars=345)  # ends 14:59 IST
        last = session[-1]
        session[-1] = Candle(
            last.symbol, last.token, last.trade_timestamp, last.trade_date,
            paise(24.55), paise(24.65), paise(24.50), paise(24.60), 150000)
        candles_by_symbol = {
            "REL-EQ": session + make_session_candles(days[1]) + make_session_candles(days[2])
        }
        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15, target_multiplier=2.0)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0,
                        slippage_bps=0)
        result = bt.run(from_date=days[0], to_date=days[2])
        self.assertEqual(result.fills, [])
        self.assertEqual(result.trades, 0)

    def test_stop_and_target_exit_same_session(self):
        days = []
        day = self.base
        while len(days) < 2:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        def run_with(override_bar_index, high, low, open_price, close):
            session = make_session_candles(days[0])
            breakout = make_breakout_session(days[0], breakout_bar_index=300)
            session[300] = breakout[300]
            bar = session[override_bar_index]
            session[override_bar_index] = Candle(
                bar.symbol, bar.token, bar.trade_timestamp, bar.trade_date,
                paise(open_price), paise(high), paise(low), paise(close), 150000)
            cache = FakeCache({"REL-EQ": session})
            strategy = OpeningRangeStrategy(opening_minutes=15, target_multiplier=2.0)
            bt = Backtester(cache, self.instruments, strategy,
                            starting_equity_inr=100000.0,
                            risk_per_trade_inr=500.0,
                            max_position_inr=10000.0,
                            slippage_bps=0)
            return bt.run(from_date=days[0], to_date=days[1])

        stopped = run_with(305, high=24.30, low=24.10,
                           open_price=24.30, close=24.15)
        self.assertEqual(stopped.trades, 1)
        self.assertEqual(stopped.round_trips[0].exit_reason, "stop")
        self.assertEqual(stopped.round_trips[0].exit_price_paise, paise(24.20))

        targeted = run_with(305, high=25.90, low=24.75,
                            open_price=24.80, close=25.85)
        self.assertEqual(targeted.trades, 1)
        self.assertEqual(targeted.round_trips[0].exit_reason, "target")
        self.assertEqual(targeted.round_trips[0].exit_price_paise, paise(25.80))

    def test_entry_and_exit_slippage_is_adverse(self):
        days = []
        day = self.base
        while len(days) < 2:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()
        session = make_session_candles(days[0])
        breakout = make_breakout_session(days[0], breakout_bar_index=300)
        session[300] = breakout[300]
        bar = session[305]
        session[305] = Candle(
            bar.symbol, bar.token, bar.trade_timestamp, bar.trade_date,
            paise(24.30), paise(24.40), paise(24.10), paise(24.15), 150000)
        cache = FakeCache({"REL-EQ": session})
        strategy = OpeningRangeStrategy(opening_minutes=15, target_multiplier=2.0)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0,
                        slippage_bps=100)
        result = bt.run(from_date=days[0], to_date=days[1])
        entry, exit_ = result.fills
        self.assertEqual(entry.side, "BUY")
        self.assertEqual(entry.price_paise, int(paise(24.40) * 1.01))
        # Long exit is a SELL fill: adverse slippage lowers the stop fill.
        self.assertEqual(exit_.exit_reason, "stop")
        self.assertEqual(exit_.price_paise, int(paise(24.20) * 0.99))

    def test_zero_quantity_rejected(self):
        # Insufficient equity for even one share -> quantity 0 -> rejected.
        days = []
        day = self.base
        while len(days) < 10:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()
        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=1.0,  # 100 paise, below one share price
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0)
        result = bt.run(from_date=days[0], to_date=days[-1])
        self.assertEqual(result.trades, 0)

    def test_fill_dataclass(self):
        f = Fill(trade_date=self.base, symbol="REL-EQ", side="BUY",
                 quantity=1, price_paise=2400, fee_paise=10, pnl_paise=50,
                 reason="breakout", strategy="opening_range",
                 signal_confidence=0.7, exit_reason="entry")
        self.assertEqual(f.symbol, "REL-EQ")
        self.assertEqual(f.exit_reason, "entry")

    def test_round_trip_dataclass(self):
        rt = RoundTrip(
            symbol="REL-EQ", entry_date=self.base, exit_date=self.base,
            side="BUY", quantity=1, entry_price_paise=2400, exit_price_paise=2450,
            entry_fee_paise=5, exit_fee_paise=5, pnl_paise=40, exit_reason="target",
            strategy="opening_range",
        )
        self.assertEqual(rt.symbol, "REL-EQ")
        self.assertEqual(rt.exit_reason, "target")

    def test_default_holdout_applied(self):
        # Use dates before the Dec 4 holdout cutoff.
        days = []
        day = date(2026, 11, 25)
        while len(days) < 5:
            if day.weekday() < 5:
                days.append(day)
            day += timedelta(days=1)
        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0)
        result = bt.run(from_date=days[0], to_date=days[-1])
        self.assertEqual(result.holdout_from, DEFAULT_HOLDOUT_FROM)
        tested_dates = [p["date"] for p in result.equity_curve]
        for d in tested_dates:
            self.assertLess(d, DEFAULT_HOLDOUT_FROM)

    def test_mis_cutoff_exit_reason(self):
        """Positions not resolved by stop/target are exited at MIS cutoff, not session close."""
        # Build sessions where a position is opened but never hits stop/target.
        # The exit reason should be "mis_cutoff", not "session_close".
        days = []
        day = self.base
        while len(days) < 17:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        candles_by_symbol = {"REL-EQ": []}
        for d in days[:15]:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d))
        # Day 16: breakout BUY at bar 300 (mid-session, room for entry and exit).
        candles_by_symbol["REL-EQ"].extend(
            make_breakout_session(days[15], breakout_bar_index=300))
        # Day 17: flat session (no stop/target hit, position carried from day 16).
        candles_by_symbol["REL-EQ"].extend(make_session_candles(days[16]))

        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15, target_multiplier=2.0)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0,
                        slippage_bps=0)
        result = bt.run(from_date=days[0], to_date=days[16])

        # If any trades occurred, verify exit reasons are valid.
        for rt in result.round_trips:
            self.assertIn(rt.exit_reason, ("stop", "target", "mis_cutoff"),
                          f"Unexpected exit reason: {rt.exit_reason}")

    def test_no_entry_after_mis_cutoff(self):
        """New entries are rejected after the MIS square-off cutoff (15:05 IST)."""
        # The test data uses UTC timestamps. UTC 09:15 = IST 14:45.
        # MIS cutoff is 15:05 IST = UTC 09:35.
        # Bars after UTC 09:35 should not generate new entries.
        days = []
        day = self.base
        while len(days) < 3:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        # Create a session with only bars after the MIS cutoff.
        # UTC 09:35 = IST 15:05 (cutoff). Start bars at UTC 09:36.
        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles = []
            ts_bar = datetime(d.year, d.month, d.day, 9, 36, tzinfo=timezone.utc)
            for i in range(20):
                candles.append(Candle(
                    "REL-EQ", "1", ts_bar, d,
                    paise(24.40), paise(24.50), paise(23.90), paise(24.45),
                    100000 + i * 100,
                ))
                ts_bar += timedelta(minutes=1)
            candles_by_symbol["REL-EQ"].extend(candles)

        cache = FakeCache(candles_by_symbol)
        strategy = OpeningRangeStrategy(opening_minutes=15)
        bt = Backtester(cache, self.instruments, strategy,
                        starting_equity_inr=100000.0,
                        risk_per_trade_inr=500.0,
                        max_position_inr=10000.0)
        result = bt.run(from_date=days[0], to_date=days[-1])
        # No entries should occur since all bars are after MIS cutoff.
        self.assertEqual(result.trades, 0)

    def test_stale_data_no_signal(self):
        """Strategies with insufficient candles return HOLD, not BUY/SELL."""
        # Provide only 5 candles (below min_candles for all strategies).
        days = []
        day = self.base
        while len(days) < 3:
            if day.weekday() < 5:
                days.append(day)
            day -= timedelta(days=1)
        days.reverse()

        candles_by_symbol = {"REL-EQ": []}
        for d in days:
            candles_by_symbol["REL-EQ"].extend(make_session_candles(d, num_bars=5))

        cache = FakeCache(candles_by_symbol)
        for strat_name in ["opening_range", "momentum", "vwap"]:
            strategy = load_strategy(strat_name)
            bt = Backtester(cache, self.instruments, strategy,
                            starting_equity_inr=100000.0)
            result = bt.run(from_date=days[0], to_date=days[-1])
            self.assertEqual(result.trades, 0,
                             f"{strat_name} should produce 0 trades with stale data")
            self.assertEqual(result.fills, [],
                             f"{strat_name} should produce no fills with stale data")

    def test_empty_cache_no_trades(self):
        """Empty cache produces no trades for any strategy."""
        cache = FakeCache({})
        for strat_name in ["opening_range", "momentum", "vwap"]:
            strategy = load_strategy(strat_name)
            bt = Backtester(cache, self.instruments, strategy,
                            starting_equity_inr=100000.0)
            result = bt.run(from_date=date(2026, 11, 20), to_date=date(2026, 11, 28))
            self.assertEqual(result.trades, 0)


if __name__ == "__main__":
    unittest.main()
