"""Tests for paper_strategy_bridge.py - PAPER-only strategy signal integration.

All tests use in-memory fixtures and synthetic candles. No real broker access,
no real orders. PAPER default; LIVE_AUTO disabled.
"""

from __future__ import annotations

import json
import unittest
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from accounting import estimate_charges
from live_execution import IST, MIS_BROKER_CUTOFF, NSE_CALENDAR
from market_data_cache import Candle, SESSION_CLOSE, SESSION_OPEN, _session_bounds
from paper_strategy_bridge import (
    ClosedPaperTrade,
    DecisionEngine,
    ENTRY_WINDOW_END,
    ENTRY_WINDOW_START,
    OpenPaperPosition,
    PaperStrategySession,
    SignalProposal,
    StrategyResult,
    StrategySignalFeed,
    SymbolEvaluation,
    resolve_signal_date,
    strategy_enabled,
    validate_quote_snapshot,
    validate_strategy_config,
)
from night_trader import validate_config
from strategy import Signal


ROOT = Path(__file__).resolve().parents[1]
UTC = timezone.utc
SIGNAL_DATE = date(2026, 12, 3)  # Thursday, before the Dec 4 holdout
SESSION_DATE = date(2026, 12, 15)
TOKEN = "12345"
SYMBOL = "TEST-EQ"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def make_candle(
    symbol: str = SYMBOL,
    token: str = TOKEN,
    price_inr: float = 10.0,
    trade_date: date = SESSION_DATE,
    hour: int = 10,
    minute: int = 0,
) -> Candle:
    ts = datetime(
        trade_date.year, trade_date.month, trade_date.day, hour, minute, tzinfo=IST
    ).astimezone(UTC)
    price = int(round(price_inr * 100))
    return Candle(symbol, token, ts, trade_date, price, price, price, price, 100000)


def make_signal(
    side: str = "BUY",
    symbol: str = SYMBOL,
    token: str = TOKEN,
    entry_inr: float | None = 10.0,
    stop_inr: float | None = 9.5,
    target_inr: float | None = 11.0,
    confidence: float = 0.7,
    as_of: date = SIGNAL_DATE,
    strategy: str = "momentum",
) -> Signal:
    return Signal(
        symbol=symbol,
        token=token,
        side=side,
        confidence=confidence,
        entry_paise=int(round(entry_inr * 100)) if entry_inr is not None else None,
        stop_paise=int(round(stop_inr * 100)) if stop_inr is not None else None,
        target_paise=int(round(target_inr * 100)) if target_inr is not None else None,
        indicators={"strategy": strategy},
        reason=f"Test {side} signal",
        as_of=as_of,
    )


def daily_candles(
    symbol: str = SYMBOL, token: str = TOKEN, as_of: date = SIGNAL_DATE
) -> list[Candle]:
    """A fully covered point-in-time daily history ending on ``as_of``."""
    out: list[Candle] = []
    day = as_of - timedelta(days=95)
    index = 0
    while day <= as_of:
        if NSE_CALENDAR.is_trading_day(day):
            price = 1000 + min(index, 50)  # rises to 10.50 INR then holds
            out.append(Candle(
                symbol, token,
                datetime(day.year, day.month, day.day, tzinfo=UTC),
                day, price, price + 5, price - 5, price, 100000,
            ))
            index += 1
        day += timedelta(days=1)
    return out


def minute_candles(
    symbol: str = SYMBOL,
    token: str = TOKEN,
    trade_date: date = SIGNAL_DATE,
    *,
    drop: set[int] | None = None,
) -> list[Candle]:
    """A complete 375-minute session where ORB and momentum turn BUY."""
    opening, closing = _session_bounds(trade_date)
    out: list[Candle] = []
    stamp = opening
    index = 0
    while stamp < closing:
        if drop and index in drop:
            index += 1
            stamp += timedelta(minutes=1)
            continue
        if index < 15:
            # Opening range 9.80-10.00 with midpoint 9.90.
            if index == 0:
                o = h = l = c = 1000
            elif index == 1:
                o, h, l, c = 1000, 1000, 980, 990
            elif index == 14:
                o, h, l, c = 990, 1000, 980, 990
            else:
                o = h = l = c = 990
        else:
            # Steady rise from 9.95 to 10.50 over the remaining minutes.
            price = 995 + int((index - 15) * 55 / 360)
            o = price
            c = price + (1 if index % 2 == 0 else 0)
            h = max(o, c) + 1
            l = min(o, c) - 1
        out.append(Candle(
            symbol, token, stamp, trade_date, o, h, l, c, 1000 + index,
        ))
        index += 1
        stamp += timedelta(minutes=1)
    return out


class FakeCache:
    """In-memory HistoricalCache substitute used by bridge and controller tests."""

    def __init__(
        self,
        daily: list[Candle] | None = None,
        minute: list[Candle] | None = None,
        *,
        absences: list[datetime] | None = None,
    ):
        self.daily = list(daily if daily is not None else daily_candles())
        self.minute = list(minute if minute is not None else minute_candles())
        self.absences = set(absences or [])
        self.fail_minutes = False

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return [
            candle for candle in self.daily
            if candle.symbol == symbol and candle.token == token
            and from_date <= candle.trade_date <= to_date
        ]

    def load_candles(
        self, symbol, token, from_timestamp=None, to_timestamp=None,
        from_date=None, to_date=None, source=None, daily_only=False,
    ):
        if daily_only:
            return self.load_candles_daily(
                symbol, token, from_date or date.min, to_date or date.max
            )
        result = []
        for candle in self.minute:
            if candle.symbol != symbol or candle.token != token:
                continue
            if from_timestamp is not None and candle.trade_timestamp < from_timestamp:
                continue
            if to_timestamp is not None and candle.trade_timestamp > to_timestamp:
                continue
            result.append(candle)
        return result

    def coverage_in_window(self, symbol, token, from_date, to_date):
        day = from_date
        expected = 0
        while day <= to_date:
            if NSE_CALENDAR.is_trading_day(day):
                expected += 1
            day += timedelta(days=1)
        fetched = len(self.load_candles_daily(symbol, token, from_date, to_date))
        return {
            "from_date": from_date.isoformat(),
            "to_date": to_date.isoformat(),
            "fetched_window": fetched,
            "expected_window": expected,
            "completeness_window": round(fetched / expected, 4) if expected else 0.0,
        }

    def coverage(self, symbol, token):
        return {"symbol": symbol, "token": token}

    def opening_range(self, candles, opening_minutes=15):
        from market_data_cache import HistoricalCache
        return HistoricalCache.opening_range(
            candles, opening_minutes=opening_minutes
        )

    def confirmed_minute_absences(
        self, symbol, token, source_name, from_date=None, to_date=None
    ):
        return [
            stamp for stamp in self.absences
            if (from_date is None or stamp.astimezone(IST).date() >= from_date)
            and (to_date is None or stamp.astimezone(IST).date() <= to_date)
        ]

    def close(self):
        pass


def instruments_fixture(extra_bad: bool = False) -> dict[str, dict]:
    instruments = {
        TOKEN: {"symbol": SYMBOL, "token": TOKEN, "name": "Test Stock"},
    }
    if extra_bad:
        instruments["999"] = {"symbol": "NOHIST-EQ", "token": "999", "name": "No History"}
    return instruments


def open_position(
    symbol: str = SYMBOL,
    *,
    token: str = TOKEN,
    quantity: int = 10,
    entry_paise: int = 1000,
    stop_paise: int = 950,
    target_paise: int = 1100,
    entry_date: date = SESSION_DATE,
    entry_fee_paise: int = 5,
    strategy: str = "momentum",
) -> OpenPaperPosition:
    return OpenPaperPosition(
        symbol=symbol,
        token=token,
        side="BUY",
        quantity=quantity,
        entry_price_paise=entry_paise,
        entry_date=entry_date,
        stop_paise=stop_paise,
        target_paise=target_paise,
        entry_fee_paise=entry_fee_paise,
        risk_per_share_paise=(entry_paise - stop_paise) if stop_paise else None,
        strategy=strategy,
        signal_confidence=0.7,
        signal_reason="Test",
        entry_timestamp=datetime(entry_date.year, entry_date.month, entry_date.day,
                                 10, 0, tzinfo=IST),
    )


def make_engine(**overrides) -> DecisionEngine:
    feed = SimpleNamespace(as_of=SIGNAL_DATE)
    kwargs = dict(
        starting_capital_inr=Decimal("10000.00"),
        max_concurrent_positions=1,
        max_daily_entries=2,
        max_daily_loss_inr=Decimal("50.00"),
        max_position_size_inr=Decimal("5000.00"),
        risk_per_trade_inr=Decimal("500.00"),
        slippage_bps=5,
        session_date=SESSION_DATE,
    )
    kwargs.update(overrides)
    return DecisionEngine(feed, **kwargs)


def quote(timestamp: datetime, *, bid: str = "10.50", ask: str = "10.55",
          bid_size: int = 100, ask_size: int = 100) -> dict:
    return {
        "symbol": SYMBOL,
        "timestamp": timestamp.astimezone(UTC).isoformat(),
        "bid": bid,
        "ask": ask,
        "bid_size": bid_size,
        "ask_size": ask_size,
    }


def build_strategy_session(
    *, cache: FakeCache | None = None, extra_bad: bool = False, **overrides
) -> PaperStrategySession:
    kwargs = dict(
        as_of=SIGNAL_DATE,
        session_date=SESSION_DATE,
        strategies=("opening_range", "momentum", "vwap"),
        starting_capital_inr=Decimal("5000.00"),
        max_concurrent_positions=1,
        max_daily_entries=2,
        max_daily_loss_inr=Decimal("50.00"),
        max_position_size_inr=Decimal("10000.00"),
        risk_per_trade_inr=Decimal("200.00"),
        slippage_bps=5,
    )
    kwargs.update(overrides)
    return PaperStrategySession(
        cache or FakeCache(), instruments_fixture(extra_bad=extra_bad), **kwargs
    )


# ---------------------------------------------------------------------------
# Config, dates and quote validation
# ---------------------------------------------------------------------------


class TestStrategyConfig(unittest.TestCase):
    def test_strategy_enabled_requires_explicit_true(self):
        self.assertFalse(strategy_enabled({}))
        self.assertFalse(strategy_enabled({"strategy": None}))
        self.assertFalse(strategy_enabled({"strategy": {"enabled": False}}))
        self.assertFalse(strategy_enabled({"strategy": {"enabled": "true"}}))
        self.assertTrue(strategy_enabled({"strategy": {"enabled": True}}))

    def test_validate_strategy_config_defaults_and_valid(self):
        default = validate_strategy_config(None)
        self.assertEqual(default, {
            "enabled": False,
            "strategies": ["opening_range", "momentum", "vwap"],
            "max_concurrent_positions": 1,
            "signal_mode": "historical",
            "evaluation_mode": "shared",
        })
        cleaned = validate_strategy_config({
            "enabled": True,
            "strategies": ["momentum", "vwap"],
            "max_concurrent_positions": 3,
        })
        self.assertEqual(cleaned, {
            "enabled": True,
            "strategies": ["momentum", "vwap"],
            "max_concurrent_positions": 3,
            "signal_mode": "historical",
            "evaluation_mode": "shared",
        })
        live = validate_strategy_config({
            "enabled": True,
            "strategies": ["opening_range", "momentum", "vwap"],
            "max_concurrent_positions": 2,
            "signal_mode": "live",
            "evaluation_mode": "independent",
            "live_symbols": ["TEST-EQ", "RELIANCE-EQ"],
        })
        self.assertEqual(live, {
            "enabled": True,
            "strategies": ["opening_range", "momentum", "vwap"],
            "max_concurrent_positions": 2,
            "signal_mode": "live",
            "evaluation_mode": "independent",
            "live_symbols": ["TEST-EQ", "RELIANCE-EQ"],
        })
        freshness = validate_strategy_config({
            "enabled": True,
            "strategies": ["opening_range"],
            "signal_mode": "live",
            "live_symbols": ["TEST-EQ"],
            "max_candle_age_seconds": 180,
        })
        self.assertEqual(freshness, {
            "enabled": True,
            "strategies": ["opening_range"],
            "max_concurrent_positions": 1,
            "signal_mode": "live",
            "evaluation_mode": "shared",
            "max_candle_age_seconds": 180,
            "live_symbols": ["TEST-EQ"],
        })

    def test_validate_strategy_config_rejects_invalid_values(self):
        invalid = [
            "nope",
            {"enabled": "yes"},
            {"strategy": 1},
            {"enabled": True, "strategies": []},
            {"enabled": True, "strategies": ["unknown"]},
            {"enabled": True, "strategies": ["momentum", "momentum"]},
            {"enabled": True, "max_concurrent_positions": True},
            {"enabled": True, "max_concurrent_positions": 0},
            {"enabled": True, "max_concurrent_positions": 101},
            {"enabled": True, "extra": 1},
            {"enabled": True, "evaluation_mode": "unknown"},
            {"enabled": True, "signal_mode": "intraday"},
            {"enabled": True, "signal_mode": "historical", "live_symbols": ["TEST-EQ"]},
            {"enabled": True, "signal_mode": "live", "live_symbols": ["bad symbol"]},
            {"enabled": True, "signal_mode": "live", "live_symbols": ["TEST-EQ", "TEST-EQ"]},
            {"enabled": True, "signal_mode": "live",
             "live_symbols": [f"SYM{i}-EQ" for i in range(21)]},
            {"enabled": True, "signal_mode": "live", "live_symbols": "TEST-EQ"},
            {"enabled": True, "max_candle_age_seconds": 0},
            {"enabled": True, "max_candle_age_seconds": 3601},
            {"enabled": True, "max_candle_age_seconds": True},
            {"enabled": True, "max_candle_age_seconds": "180"},
            {"enabled": True, "max_candle_age_seconds": 180.0},
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_strategy_config(value)

    def test_validate_config_allows_empty_rules_only_for_enabled_strategy(self):
        config = json.loads((ROOT / "config.example.json").read_bytes())
        config["rules"] = {}
        with self.assertRaisesRegex(ValueError, "watchlist rules"):
            validate_config(config)
        config["strategy"] = {"enabled": False, "strategies": ["momentum"],
                              "max_concurrent_positions": 1}
        with self.assertRaisesRegex(ValueError, "watchlist rules"):
            validate_config(config)
        config["strategy"] = {"enabled": True, "strategies": ["momentum"],
                              "max_concurrent_positions": 1}
        self.assertEqual(validate_config(config), config)


class TestResolveSignalDate(unittest.TestCase):
    def test_clamps_before_today_and_holdout(self):
        self.assertEqual(
            resolve_signal_date(date(2026, 12, 23), date(2026, 12, 4)),
            date(2026, 12, 3),
        )

    def test_uses_previous_trading_day(self):
        self.assertEqual(
            resolve_signal_date(date(2026, 12, 16), date(2027, 1, 1)),
            date(2026, 12, 15),
        )

    def test_skips_weekend_and_exchange_holiday(self):
        # 2026-12-27 is Sunday and 2026-12-25 is the Christmas holiday.
        self.assertEqual(
            resolve_signal_date(date(2026, 12, 28), date(2027, 1, 15)),
            date(2026, 12, 24),
        )


class TestValidateQuoteSnapshot(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)

    def test_accepts_fresh_complete_quote_and_converts_to_paise(self):
        raw = [quote(self.now, bid="10.00", ask="10.05", bid_size=12, ask_size=34)]
        valid, reasons, errors = validate_quote_snapshot(
            raw, [SYMBOL], self.now, max_spread_bps=50,
        )
        self.assertEqual(errors, [])
        self.assertEqual(reasons, {})
        accepted = valid[SYMBOL]
        self.assertEqual(accepted["bid_paise"], 1000)
        self.assertEqual(accepted["ask_paise"], 1005)
        self.assertEqual(accepted["bid_size"], 12)
        self.assertEqual(accepted["ask_size"], 34)
        self.assertAlmostEqual(accepted["spread_bps"], 50.0, places=6)
        self.assertEqual(accepted["quote_time"], self.now.astimezone(UTC))

    def test_rejects_stale_future_wrong_date_and_spread(self):
        cases = [
            (quote(self.now - timedelta(seconds=61)), "stale"),
            (quote(self.now + timedelta(seconds=5)), "future"),
            (quote(self.now - timedelta(days=1)), "today's Indian trading date"),
        ]
        for raw_quote, expected in cases:
            with self.subTest(expected=expected):
                valid, reasons, errors = validate_quote_snapshot(
                    [raw_quote], [SYMBOL], self.now, max_quote_age_seconds=60,
                )
                self.assertEqual(valid, {})
                self.assertIn(expected, reasons[SYMBOL])
                self.assertEqual(errors, [])
        valid, reasons, _ = validate_quote_snapshot(
            [quote(self.now, bid="10.00", ask="10.06")], [SYMBOL], self.now,
            max_spread_bps=50,
        )
        self.assertEqual(valid, {})
        self.assertIn("exceeds limit 50 bps", reasons[SYMBOL])

    def test_rejects_missing_duplicate_crossed_and_malformed(self):
        missing_valid, missing_reasons, _ = validate_quote_snapshot(
            [], [SYMBOL], self.now,
        )
        self.assertEqual(missing_valid, {})
        self.assertIn("Missing quote", missing_reasons[SYMBOL])

        duplicate_valid, duplicate_reasons, _ = validate_quote_snapshot(
            [quote(self.now), quote(self.now)], [SYMBOL], self.now,
        )
        self.assertEqual(duplicate_valid, {})
        self.assertIn("Duplicate quote", duplicate_reasons[SYMBOL])

        crossed_valid, crossed_reasons, _ = validate_quote_snapshot(
            [quote(self.now, bid="10.60", ask="10.50")], [SYMBOL], self.now,
        )
        self.assertEqual(crossed_valid, {})
        self.assertIn("ask is below bid", crossed_reasons[SYMBOL])

        for bad_sizes in ({"bid_size": 0}, {"ask_size": "10"}, {"bid_size": True}):
            row = quote(self.now)
            row.update(bad_sizes)
            valid, reasons, _ = validate_quote_snapshot([row], [SYMBOL], self.now)
            self.assertEqual(valid, {})
            self.assertIn("positive integer", reasons[SYMBOL])

        row = quote(self.now)
        row["bid"] = "not-a-price"
        valid, reasons, _ = validate_quote_snapshot([row], [SYMBOL], self.now)
        self.assertEqual(valid, {})
        self.assertIn("bid must be", reasons[SYMBOL])

        row = quote(self.now)
        row["timestamp"] = "2026-12-15T10:00:00"  # no UTC offset
        valid, reasons, _ = validate_quote_snapshot([row], [SYMBOL], self.now)
        self.assertEqual(valid, {})
        self.assertIn("UTC offset", reasons[SYMBOL])

    def test_non_list_and_malformed_rows_report_errors(self):
        valid, reasons, errors = validate_quote_snapshot(
            {"symbol": SYMBOL}, [SYMBOL], self.now,
        )
        self.assertEqual(valid, {})
        self.assertIn("not a list", reasons[SYMBOL])
        self.assertEqual(errors, ["Quote snapshot is not a list."])

        valid, reasons, errors = validate_quote_snapshot(
            ["bad-row"], [SYMBOL], self.now,
        )
        self.assertEqual(valid, {})
        self.assertIn("Missing quote", reasons[SYMBOL])
        self.assertEqual(errors, ["Quote snapshot contains a malformed row."])

    def test_naive_clock_is_rejected(self):
        with self.assertRaises(ValueError):
            validate_quote_snapshot([], [SYMBOL], datetime(2026, 12, 15, 10, 0))


# ---------------------------------------------------------------------------
# Signal feed
# ---------------------------------------------------------------------------


class TestStrategySignalFeed(unittest.TestCase):
    def test_init_and_unknown_strategy(self):
        feed = StrategySignalFeed(FakeCache(), instruments_fixture(), as_of=SIGNAL_DATE)
        self.assertEqual(feed.as_of, SIGNAL_DATE)
        self.assertEqual(feed.strategies, ["opening_range", "momentum", "vwap"])
        with self.assertRaises(ValueError):
            StrategySignalFeed(FakeCache(), instruments_fixture(), strategies=["bogus"])

    def test_scan_ranks_once_and_records_selection_and_rejections(self):
        cache = FakeCache()
        feed = StrategySignalFeed(
            cache, instruments_fixture(extra_bad=True), as_of=SIGNAL_DATE
        )
        with patch.object(StrategySignalFeed, "rank_once", wraps=feed.rank_once) as ranked:
            scan = feed.scan(5)
            feed.get_shortlist(5)
        self.assertEqual(ranked.call_count, 2)  # outcome cached after first call
        self.assertEqual(scan["as_of"], SIGNAL_DATE.isoformat())
        self.assertEqual(scan["data_source"], "historical_cache")
        self.assertEqual(scan["universe_size"], 2)
        self.assertEqual(scan["shortlist_size"], 1)
        self.assertEqual(scan["evaluated_count"], 1)
        candidate = scan["candidates"][0]
        self.assertEqual(candidate["symbol"], SYMBOL)
        self.assertIn("rank #1", candidate["selection_reason"])
        self.assertIsNone(candidate["rejection_reason"])
        self.assertEqual(candidate["candle_count"], 375)
        self.assertEqual(candidate["expected_bars"], 375)
        self.assertEqual(candidate["missing_bars"], 0)
        self.assertEqual(candidate["unresolved_missing_bars"], 0)
        signals = {item["strategy"]: item for item in candidate["signals"]}
        self.assertEqual(signals["opening_range"]["side"], "BUY")
        self.assertEqual(signals["opening_range"]["entry_inr"], 10.5)
        self.assertEqual(signals["opening_range"]["stop_inr"], 9.9)
        self.assertEqual(signals["opening_range"]["target_inr"], 10.9)
        self.assertEqual(signals["momentum"]["side"], "BUY")
        self.assertEqual(signals["vwap"]["side"], "HOLD")
        self.assertEqual(scan["rejected_count"], 1)
        self.assertEqual(scan["rejected"][0]["symbol"], "NOHIST-EQ")
        self.assertIn("No usable price history", scan["rejected"][0]["reason"])

    def test_incomplete_minute_session_is_rejected_without_signals(self):
        cache = FakeCache(minute=minute_candles(drop={370, 371, 372, 373, 374}))
        feed = StrategySignalFeed(cache, instruments_fixture(), as_of=SIGNAL_DATE)
        evaluation = feed.evaluate_symbol(SYMBOL, TOKEN)
        self.assertEqual(evaluation.signals, [])
        self.assertIn("Incomplete minute session", evaluation.rejection_reason)
        self.assertEqual(evaluation.expected_bars, 375)
        self.assertEqual(evaluation.candle_count, 370)
        self.assertEqual(evaluation.missing_bars, 5)
        self.assertEqual(evaluation.unresolved_missing_bars, 5)
        scan = feed.scan()
        candidate = scan["candidates"][0]
        self.assertIn("Incomplete minute session", candidate["rejection_reason"])
        self.assertEqual(candidate["signals"], [])

    def test_confirmed_minute_absences_resolve_coverage_without_fabrication(self):
        full = minute_candles()
        dropped_indices = {10, 200, 374}
        missing = [
            full[index].trade_timestamp for index in sorted(dropped_indices)
        ]
        cache = FakeCache(
            minute=minute_candles(drop=dropped_indices), absences=missing,
        )
        feed = StrategySignalFeed(cache, instruments_fixture(), as_of=SIGNAL_DATE)
        evaluation = feed.evaluate_symbol(SYMBOL, TOKEN)
        self.assertIsNone(evaluation.rejection_reason)
        self.assertEqual(len(evaluation.signals), 3)
        self.assertEqual(evaluation.candle_count, 372)
        self.assertEqual(evaluation.expected_bars, 375)
        self.assertEqual(evaluation.missing_bars, 3)
        self.assertEqual(evaluation.unresolved_missing_bars, 0)
        # Candles were not invented for the confirmed absences.
        loaded = cache.load_candles(SYMBOL, TOKEN)
        self.assertEqual(len(loaded), 372)
        present = {c.trade_timestamp for c in loaded}
        self.assertEqual(present & set(missing), set())

    def test_completely_absent_session_returns_hold_reason(self):
        full = minute_candles()
        cache = FakeCache(
            minute=[],
            absences=[c.trade_timestamp for c in full],
        )
        feed = StrategySignalFeed(cache, instruments_fixture(), as_of=SIGNAL_DATE)
        evaluation = feed.evaluate_symbol(SYMBOL, TOKEN)
        self.assertEqual(evaluation.candle_count, 0)
        self.assertEqual(len(evaluation.signals), 3)
        self.assertTrue(all(item.signal.side == "HOLD" for item in evaluation.signals))
        self.assertIn("no traded minute candles", evaluation.rejection_reason)
        self.assertEqual(evaluation.unresolved_missing_bars, 0)

    def test_non_trading_day_is_rejected(self):
        feed = StrategySignalFeed(
            FakeCache(), instruments_fixture(), as_of=date(2026, 12, 6)
        )
        evaluation = feed.evaluate_symbol(SYMBOL, TOKEN)
        self.assertIn("No NSE trading session expected", evaluation.rejection_reason)

    def test_compute_signals_backward_compatible_helper(self):
        feed = StrategySignalFeed(FakeCache(), instruments_fixture(), as_of=SIGNAL_DATE)
        signals = feed.compute_signals(SYMBOL, TOKEN)
        self.assertEqual(len(signals), 3)
        self.assertTrue(all(isinstance(signal, Signal) for signal in signals))

    def test_strategy_exception_is_recorded_as_failure(self):
        feed = StrategySignalFeed(
            FakeCache(), instruments_fixture(), strategies=["momentum"],
            as_of=SIGNAL_DATE,
        )
        with patch("paper_strategy_bridge.load_strategy") as loader:
            loader.side_effect = RuntimeError("boom")
            evaluation = feed.evaluate_symbol(SYMBOL, TOKEN)
        self.assertEqual(evaluation.signals, [])
        self.assertIn("All strategies failed", evaluation.rejection_reason)
        self.assertIn("momentum: RuntimeError: boom", evaluation.failures[0])


# ---------------------------------------------------------------------------
# Dataclasses and decision engine
# ---------------------------------------------------------------------------


class TestDataclasses(unittest.TestCase):
    def test_signal_proposal_to_dict(self):
        proposal = SignalProposal(
            symbol=SYMBOL, token=TOKEN, side="BUY", strategy="momentum",
            confidence=0.7512, entry_paise=1000, stop_paise=950,
            target_paise=1100, quantity=10, risk_per_share_paise=50,
            estimated_entry_fee_paise=5, estimated_exit_fee_paise=6,
            reason="Test", as_of=SESSION_DATE,
            timestamp=datetime(2026, 12, 15, 10, 0, tzinfo=IST),
            signal_date=SIGNAL_DATE,
        )
        payload = proposal.to_dict()
        self.assertEqual(payload["symbol"], SYMBOL)
        self.assertEqual(payload["entry_inr"], 10.0)
        self.assertEqual(payload["stop_inr"], 9.5)
        self.assertEqual(payload["target_inr"], 11.0)
        self.assertEqual(payload["quantity"], 10)
        self.assertEqual(payload["strategy"], "momentum")
        self.assertEqual(payload["signal_date"], SIGNAL_DATE.isoformat())
        self.assertEqual(payload["confidence"], 0.7512)

    def test_signal_proposal_none_stop_and_trade_pnl(self):
        proposal = SignalProposal(
            symbol=SYMBOL, token=TOKEN, side="SELL", strategy="vwap",
            confidence=0.5, entry_paise=1000, stop_paise=None, target_paise=None,
            quantity=5, risk_per_share_paise=None,
            estimated_entry_fee_paise=0, estimated_exit_fee_paise=3,
            reason="Exit", as_of=SESSION_DATE,
            timestamp=datetime(2026, 12, 15, 10, 0, tzinfo=IST),
        )
        self.assertIsNone(proposal.to_dict()["stop_inr"])
        trade = ClosedPaperTrade(
            symbol=SYMBOL, token=TOKEN, strategy="momentum", side="BUY",
            quantity=10, entry_price_paise=1000, exit_price_paise=1100,
            entry_date=SESSION_DATE, exit_date=SESSION_DATE,
            entry_fee_paise=5, exit_fee_paise=7, gross_pnl_paise=1000,
            exit_reason="target", signal_confidence=0.7,
        )
        self.assertEqual(trade.total_fees_paise, 12)
        self.assertEqual(trade.net_pnl_paise, 988)

    def test_open_position_cost_basis_includes_entry_fee(self):
        position = open_position(quantity=10, entry_paise=1000, entry_fee_paise=5)
        self.assertEqual(position.cost_basis_paise, 10005)


class TestDecisionEngine(unittest.TestCase):
    def test_init_validation(self):
        with self.assertRaises(ValueError):
            make_engine(starting_capital_inr=Decimal("0"))
        with self.assertRaises(ValueError):
            make_engine(max_concurrent_positions=0)
        with self.assertRaises(ValueError):
            make_engine(max_daily_entries=0)
        with self.assertRaises(ValueError):
            make_engine(slippage_bps=1001)
        engine = make_engine()
        self.assertEqual(engine.starting_capital_paise, 1000000)
        self.assertEqual(engine.entry_start, ENTRY_WINDOW_START)
        self.assertEqual(engine.entry_end, ENTRY_WINDOW_END)
        self.assertEqual(engine.exit_after, MIS_BROKER_CUTOFF)

    def test_limits_and_can_enter_checks(self):
        engine = make_engine()
        self.assertEqual(engine._can_enter(SYMBOL, SESSION_DATE, time(10, 0)),
                         (True, "OK"))
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(9, 0))
        self.assertFalse(can)
        self.assertIn("Outside entry window", reason)
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(14, 30))
        self.assertFalse(can)
        self.assertIn("Outside entry window", reason)

        engine.open_positions[SYMBOL] = open_position()
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(10, 0))
        self.assertFalse(can)
        self.assertIn("Already have an open position", reason)
        can, reason = engine._can_enter("OTHER-EQ", SESSION_DATE, time(10, 0))
        self.assertFalse(can)
        self.assertIn("Max concurrent positions", reason)

        engine = make_engine(max_concurrent_positions=2, max_daily_entries=2)
        engine.open_positions["OTHER-EQ"] = open_position(symbol="OTHER-EQ")
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(10, 0))
        self.assertTrue(can)
        engine.open_positions[SYMBOL] = open_position()
        can, reason = engine._can_enter("THIRD-EQ", SESSION_DATE, time(10, 0))
        self.assertIn("Max concurrent positions", reason)

        engine = make_engine()
        engine.daily_entries[SESSION_DATE] = 2
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(10, 0))
        self.assertFalse(can)
        self.assertIn("Max daily entries", reason)

        engine = make_engine()
        engine.daily_realized_pnl[SESSION_DATE] = -5000
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(10, 0))
        self.assertFalse(can)
        self.assertIn("Daily loss limit", reason)

        engine = make_engine()
        engine.daily_halted[SESSION_DATE] = True
        can, reason = engine._can_enter(SYMBOL, SESSION_DATE, time(10, 0))
        self.assertFalse(can)
        self.assertIn("Daily loss limit", reason)

    def test_process_buy_signal_is_proposal_only_and_applies_slippage(self):
        engine = make_engine()
        signal = make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5,
                             target_inr=11.0)
        now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        proposal = engine.process_signal(signal, now=now)
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal.side, "BUY")
        self.assertEqual(proposal.entry_paise, 1001)  # 5 bps adverse
        self.assertEqual(proposal.stop_paise, 950)
        self.assertEqual(proposal.target_paise, 1100)
        self.assertEqual(proposal.signal_date, SIGNAL_DATE)
        self.assertGreater(proposal.quantity, 0)
        self.assertLessEqual(proposal.quantity * 1001, engine.max_position_size_paise)
        self.assertGreater(proposal.estimated_entry_fee_paise, 0)
        self.assertGreater(proposal.estimated_exit_fee_paise, 0)
        # Proposal must not mutate engine state.
        self.assertEqual(engine.open_positions, {})
        self.assertEqual(engine.daily_entries, {})
        self.assertEqual(engine.cash_paise, engine.starting_capital_paise)
        self.assertEqual(engine.fills, [])

    def test_process_signal_rejections(self):
        engine = make_engine()
        now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        self.assertIsNone(engine.process_signal(
            make_signal(side="HOLD"), now=now,
        ))
        self.assertIn("HOLD", engine.last_reason)
        self.assertIsNone(engine.process_signal(
            make_signal(side="BUY", stop_inr=None), now=now,
        ))
        self.assertIn("missing a stop or target", engine.last_reason)
        self.assertIsNone(engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, stop_inr=10.1), now=now,
        ))
        self.assertIn("at or below strategy stop", engine.last_reason)
        self.assertIsNone(engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, target_inr=10.1),
            now=now, ask_paise=1050,
        ))
        self.assertIn("at or above strategy target", engine.last_reason)
        self.assertIsNone(engine.process_signal(
            make_signal(side="BUY"), now=datetime(2026, 12, 15, 15, 0, tzinfo=IST),
        ))
        self.assertIn("Outside entry window", engine.last_reason)
        self.assertIsNone(engine.process_signal(
            make_signal(side="SELL"), now=now,
        ))
        self.assertIn("No open PAPER position", engine.last_reason)
        # No quote/price available.
        self.assertIsNone(engine.process_signal(
            make_signal(side="BUY", entry_inr=None), now=now,
        ))
        self.assertIn("No valid quote", engine.last_reason)

    def test_process_sell_signal_for_open_position(self):
        engine = make_engine()
        engine.open_positions[SYMBOL] = open_position(quantity=10)
        now = datetime(2026, 12, 15, 14, 0, tzinfo=IST)
        signal = make_signal(side="SELL", entry_inr=11.0, strategy="vwap")
        proposal = engine.process_signal(signal, now=now, bid_paise=1100)
        self.assertIsNotNone(proposal)
        self.assertEqual(proposal.side, "SELL")
        self.assertEqual(proposal.quantity, 10)
        self.assertEqual(proposal.entry_paise, 1099)  # 5 bps adverse
        self.assertIn("vwap exit", proposal.reason)
        self.assertGreater(proposal.estimated_exit_fee_paise, 0)
        # Still a proposal only.
        self.assertIn(SYMBOL, engine.open_positions)
        self.assertEqual(engine.closed_trades, [])

    def test_execute_buy_then_sell_proposal_updates_accounting(self):
        engine = make_engine()
        now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        signal = make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5,
                             target_inr=11.0)
        proposal = engine.process_signal(signal, now=now)
        position = engine.execute_proposal(proposal)
        self.assertIsInstance(position, OpenPaperPosition)
        self.assertIn(SYMBOL, engine.open_positions)
        self.assertEqual(engine.daily_entries[SESSION_DATE], 1)
        self.assertEqual(engine.daily_reserved_paise[SESSION_DATE],
                         position.cost_basis_paise)
        self.assertEqual(engine.cash_paise,
                         engine.starting_capital_paise - position.cost_basis_paise)
        self.assertEqual(engine.fees_paid_paise, position.entry_fee_paise)
        self.assertEqual(len(engine.fills), 1)
        self.assertEqual(engine.fills[0]["side"], "BUY")
        self.assertEqual(engine.fills[0]["qty"], position.quantity)
        self.assertEqual(engine.fills[0]["price"], position.entry_price_paise)
        # Duplicate entry is rejected.
        duplicate = engine.process_signal(signal, now=now)
        self.assertIsNone(duplicate)
        self.assertIn("Already have an open position", engine.last_reason)

        sell_now = datetime(2026, 12, 15, 14, 0, tzinfo=IST)
        sell_signal = make_signal(side="SELL", entry_inr=11.0)
        sell_proposal = engine.process_signal(
            sell_signal, now=sell_now, bid_paise=1100,
        )
        trade = engine.execute_proposal(sell_proposal)
        self.assertIsInstance(trade, ClosedPaperTrade)
        self.assertNotIn(SYMBOL, engine.open_positions)
        self.assertEqual(len(engine.closed_trades), 1)
        self.assertEqual(len(engine.fills), 2)
        self.assertEqual(engine.fills[1]["side"], "SELL")
        self.assertEqual(engine.fills[1]["exit_reason"], "strategy_exit")
        self.assertEqual(trade.entry_price_paise, position.entry_price_paise)
        self.assertEqual(trade.exit_price_paise, 1099)
        self.assertEqual(
            trade.net_pnl_paise,
            (1099 - position.entry_price_paise) * position.quantity
            - position.entry_fee_paise - trade.exit_fee_paise,
        )
        self.assertEqual(engine.realized_pnl_paise, trade.net_pnl_paise)
        self.assertEqual(engine.daily_realized_pnl[SESSION_DATE], trade.net_pnl_paise)
        self.assertEqual(engine.daily_reserved_paise[SESSION_DATE], 0)
        self.assertEqual(
            engine.cash_paise,
            engine.starting_capital_paise - position.cost_basis_paise
            + 1099 * position.quantity - trade.exit_fee_paise,
        )

    def test_execute_proposal_enforces_budget_position_and_risk_limits(self):
        # Insufficient cash.
        engine = make_engine(starting_capital_inr=Decimal("5.00"),
                             max_position_size_inr=Decimal("10000.00"),
                             risk_per_trade_inr=Decimal("10000.00"),
                             slippage_bps=0)
        now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        proposal = engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5), now=now,
        )
        self.assertIsNone(proposal)  # one share costs 1000 paise plus fee
        self.assertIn("Insufficient cash", engine.last_reason)

        # Position notional exceeds max position size.
        engine = make_engine(max_position_size_inr=Decimal("500.00"),
                             risk_per_trade_inr=Decimal("1000.00"))
        proposal = engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5), now=now,
        )
        self.assertIsNotNone(proposal)
        proposal.quantity = 100  # 1000 INR notional > 500 INR cap
        self.assertIsNone(engine.execute_proposal(proposal))
        self.assertIn("exceeds the configured maximum", engine.last_reason)

        # Planned risk exceeds per-entry risk budget.
        engine = make_engine(risk_per_trade_inr=Decimal("10.00"),
                             max_position_size_inr=Decimal("10000.00"))
        proposal = engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5), now=now,
        )
        self.assertIsNotNone(proposal)
        proposal.quantity = 100  # 51 paise/share risk = 51 INR + fees > 10 INR cap
        self.assertIsNone(engine.execute_proposal(proposal))
        self.assertIn("Planned loss exceeds", engine.last_reason)

    def test_daily_loss_limit_halts_new_entries(self):
        engine = make_engine(
            starting_capital_inr=Decimal("10000.00"),
            max_position_size_inr=Decimal("1000.00"),
            risk_per_trade_inr=Decimal("1000.00"),
            max_daily_loss_inr=Decimal("10.00"),
            slippage_bps=0,
        )
        now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        proposal = engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5,
                        target_inr=11.0),
            now=now,
        )
        self.assertIsNotNone(proposal)
        position = engine.execute_proposal(proposal)
        # Force a loss larger than the daily limit (entry ~1000 paise, exit 500).
        trade = engine.close_position(
            SYMBOL, 500, datetime(2026, 12, 15, 10, 30, tzinfo=IST),
            SESSION_DATE, reason="stop", exit_reason="stop",
        )
        self.assertIsNotNone(trade)
        self.assertTrue(engine.daily_halted[SESSION_DATE])
        can, reason = engine._can_enter("OTHER-EQ", SESSION_DATE, time(11, 0))
        self.assertFalse(can)
        self.assertIn("Daily loss limit", reason)
        # close_position itself does not mutate open_positions twice
        self.assertNotIn(SYMBOL, engine.open_positions)
        self.assertEqual(len(engine.closed_trades), 1)

    def test_closed_trades_record_entry_and_exit_timestamps(self):
        engine = make_engine()
        entered_at = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        proposal = engine.process_signal(
            make_signal(side="BUY", entry_inr=10.0, stop_inr=9.5, target_inr=11.0),
            now=entered_at,
        )
        self.assertIsNotNone(proposal)
        position = engine.execute_proposal(proposal)
        self.assertIsNotNone(position)
        exited_at = datetime(2026, 12, 15, 10, 30, tzinfo=IST)
        trade = engine.close_position(
            SYMBOL, 1100, exited_at, SESSION_DATE,
            reason="target", exit_reason="target",
        )
        self.assertIsNotNone(trade)
        self.assertEqual(trade.entry_at, entered_at)
        self.assertEqual(trade.exit_at, exited_at)
        self.assertEqual(trade.entry_at, position.entry_timestamp)

        engine.open_positions[SYMBOL] = open_position()
        closed = engine.check_exits({SYMBOL: 940}, now=exited_at)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].entry_at, open_position().entry_timestamp)
        self.assertEqual(closed[0].exit_at, exited_at)

        legacy = ClosedPaperTrade(
            symbol=SYMBOL, token=TOKEN, strategy="momentum", side="BUY",
            quantity=10, entry_price_paise=1000, exit_price_paise=1100,
            entry_date=SESSION_DATE, exit_date=SESSION_DATE,
            entry_fee_paise=5, exit_fee_paise=7, gross_pnl_paise=1000,
            exit_reason="target", signal_confidence=0.7,
        )
        self.assertIsNone(legacy.entry_at)
        self.assertIsNone(legacy.exit_at)

    def test_check_exits_stop_target_cutoff_and_schedule(self):
        base_now = datetime(2026, 12, 15, 14, 0, tzinfo=IST)

        engine = make_engine()
        engine.open_positions[SYMBOL] = open_position()
        closed = engine.check_exits({SYMBOL: 940}, now=base_now)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].exit_reason, "stop")
        self.assertNotIn(SYMBOL, engine.open_positions)

        engine = make_engine()
        engine.open_positions[SYMBOL] = open_position()
        closed = engine.check_exits({SYMBOL: 1110}, now=base_now)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].exit_reason, "target")

        engine = make_engine()
        engine.open_positions[SYMBOL] = open_position()
        self.assertEqual(engine.check_exits({SYMBOL: 1050}, now=base_now), [])
        self.assertEqual(engine.check_exits({}, now=base_now), [])
        self.assertEqual(engine.check_exits({SYMBOL: None}, now=base_now), [])

        cutoff = datetime(2026, 12, 15, 15, 5, tzinfo=IST)
        engine = make_engine()
        engine.open_positions[SYMBOL] = open_position()
        closed = engine.check_exits({SYMBOL: 1050}, now=cutoff)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].exit_reason, "mis_cutoff")

        engine = make_engine(exit_after=time(14, 55))
        engine.open_positions[SYMBOL] = open_position()
        closed = engine.check_exits(
            {SYMBOL: 1050}, now=datetime(2026, 12, 15, 14, 56, tzinfo=IST),
        )
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].exit_reason, "session_exit")

        engine = make_engine(close_time=time(14, 0))
        engine.open_positions[SYMBOL] = open_position()
        closed = engine.check_exits({SYMBOL: 1050}, now=base_now)
        self.assertEqual(len(closed), 1)
        self.assertEqual(closed[0].exit_reason, "session_close")

    def test_slippage_and_estimated_mis_charges(self):
        engine = make_engine(slippage_bps=5)
        self.assertGreater(engine._apply_slippage(100000, "BUY"), 100000)
        self.assertLess(engine._apply_slippage(100000, "SELL"), 100000)
        engine_zero = make_engine(slippage_bps=0)
        self.assertEqual(engine_zero._apply_slippage(1000, "BUY"), 1000)
        fee_paise = engine._estimate_fees(SYMBOL, "BUY", 1000, 10)
        expected = estimate_charges("MIS", "B", Decimal("10.00"), 10)["total"]
        self.assertEqual(fee_paise, int(Decimal(expected) * 100 + Decimal("0.5")))
        self.assertGreater(fee_paise, 0)

    def test_position_sizing_respects_stop_risk_and_available_cash(self):
        engine = make_engine()
        qty = engine._compute_position_size(1000, 950)
        self.assertGreater(qty, 0)
        self.assertLessEqual(qty * 1000, engine.max_position_size_paise)
        self.assertEqual(engine._compute_position_size(1000, None), 0)
        self.assertEqual(engine._compute_position_size(1000, 1000), 0)
        self.assertEqual(engine._compute_position_size(1000, 1001), 0)
        slack = engine._compute_position_size(1000, 999)
        self.assertLessEqual(slack, engine.max_position_size_paise // 1000)

        tight = make_engine(
            risk_per_trade_inr=Decimal("50.00"),
            max_position_size_inr=Decimal("100000.00"),
            starting_capital_inr=Decimal("100000.00"),
        )
        risk_qty = tight._compute_position_size(1000, 900)
        self.assertGreater(risk_qty, 0)
        self.assertLessEqual(risk_qty * 100, 5000)  # 50 INR risk budget
        self.assertEqual(engine._compute_position_size(1000, 950, 100), 0)
        self.assertLessEqual(engine._compute_position_size(1000, 950, 1050), 1)

    def test_status_and_performance_report(self):
        engine = make_engine()
        status = engine.status(SESSION_DATE)
        self.assertEqual(status["capital_inr"], 10000.0)
        self.assertEqual(status["open_position_count"], 0)
        self.assertEqual(status["closed_trades_count"], 0)
        self.assertEqual(status["daily_entries"], 0)
        self.assertEqual(status["limits"]["max_daily_entries"], 2)
        empty = engine.performance_report(SESSION_DATE)
        self.assertEqual(empty["total_trades"], 0)
        self.assertEqual(empty["win_rate"], 0)
        self.assertEqual(empty["net_pnl_inr"], 0)
        self.assertIsNone(empty["profit_factor"])

        engine.closed_trades.extend([
            ClosedPaperTrade(
                symbol=SYMBOL, token=TOKEN, strategy="momentum", side="BUY",
                quantity=10, entry_price_paise=1000, exit_price_paise=1100,
                entry_date=SESSION_DATE, exit_date=SESSION_DATE,
                entry_fee_paise=5, exit_fee_paise=5, gross_pnl_paise=1000,
                exit_reason="target", signal_confidence=0.7,
            ),
            ClosedPaperTrade(
                symbol="OTHER-EQ", token="2", strategy="vwap", side="BUY",
                quantity=10, entry_price_paise=1000, exit_price_paise=940,
                entry_date=SESSION_DATE, exit_date=SESSION_DATE,
                entry_fee_paise=5, exit_fee_paise=5, gross_pnl_paise=-600,
                exit_reason="stop", signal_confidence=0.6,
            ),
        ])
        report = engine.performance_report(SESSION_DATE)
        self.assertEqual(report["total_trades"], 2)
        self.assertEqual(report["winning_trades"], 1)
        self.assertEqual(report["losing_trades"], 1)
        self.assertEqual(report["win_rate"], 0.5)
        self.assertEqual(report["gross_pnl_inr"], 4.0)
        self.assertEqual(report["fees_inr"], 0.2)
        self.assertEqual(report["net_pnl_inr"], 3.8)
        self.assertEqual(report["by_strategy"]["momentum"]["trades"], 1)
        self.assertEqual(report["by_strategy"]["vwap"]["losing"], 1)
        self.assertEqual(report["exit_reasons"], {"stop": 1, "target": 1})
        self.assertIsNotNone(report["profit_factor"])
        self.assertAlmostEqual(report["profit_factor"], 990 / 610, places=3)


# ---------------------------------------------------------------------------
# PaperStrategySession integration (no I/O)
# ---------------------------------------------------------------------------


class TestPaperStrategySession(unittest.TestCase):
    def test_run_scan_and_status(self):
        session = build_strategy_session(extra_bad=True)
        self.assertEqual(session.as_of, SIGNAL_DATE)
        self.assertEqual(session.session_date, SESSION_DATE)
        scan = session.run_scan()
        self.assertEqual(scan["shortlist_size"], 1)
        self.assertEqual(scan["rejected_count"], 1)
        self.assertIs(session.last_scan, scan)
        status = session.status()
        self.assertEqual(status["as_of"], SIGNAL_DATE.isoformat())
        self.assertEqual(status["session_date"], SESSION_DATE.isoformat())
        self.assertEqual(status["scan"]["evaluated_count"], 1)
        self.assertEqual(status["engine"]["capital_inr"], 5000.0)
        self.assertEqual(status["performance"]["total_trades"], 0)

    def test_process_quotes_enters_on_valid_quote_and_exits_on_stop(self):
        session = build_strategy_session()
        session.run_scan()
        quote_payload = {SYMBOL: {
            "bid_paise": 1049, "ask_paise": 1050,
            "bid_size": 100, "ask_size": 100,
        }}
        result = session.process_quotes(
            quote_payload, datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        )
        self.assertEqual(len(result["fills"]), 1)
        fill = result["fills"][0]
        self.assertEqual(fill["side"], "BUY")
        self.assertEqual(fill["price"], 1051)
        self.assertEqual(fill["strategy"], "opening_range")
        self.assertGreater(fill["qty"], 0)
        self.assertEqual(result["open_positions"], 1)
        kinds = [event["kind"] for event in result["events"]]
        self.assertIn("FILL", kinds)
        self.assertIn("BUY", kinds)
        position = session.decision_engine.open_positions[SYMBOL]
        self.assertEqual(position.stop_paise, 990)
        self.assertEqual(position.target_paise, 1090)
        self.assertGreater(session.equity_paise(), 0)

        # Repeated quotes do not double-enter.
        again = session.process_quotes(
            quote_payload, datetime(2026, 12, 15, 10, 1, tzinfo=IST)
        )
        self.assertEqual(again["fills"], [])
        self.assertEqual(again["open_positions"], 1)

        # Bid at/below stop exits via check_exits.
        stopped = session.process_quotes(
            {SYMBOL: {"bid_paise": 980, "ask_paise": 981}},
            datetime(2026, 12, 15, 10, 2, tzinfo=IST),
        )
        self.assertEqual(len(stopped["fills"]), 1)
        self.assertEqual(stopped["fills"][0]["side"], "SELL")
        self.assertEqual(stopped["fills"][0]["exit_reason"], "stop")
        self.assertEqual(stopped["open_positions"], 0)
        self.assertEqual(session.decision_engine.closed_trades[0].exit_reason, "stop")

    def test_mis_cutoff_closes_open_position(self):
        session = build_strategy_session()
        session.run_scan()
        entered = session.process_quotes(
            {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}},
            datetime(2026, 12, 15, 10, 0, tzinfo=IST),
        )
        self.assertEqual(entered["open_positions"], 1)
        cutoff = datetime(2026, 12, 15, 15, 5, tzinfo=IST)
        closed = session.process_quotes(
            {SYMBOL: {"bid_paise": 1020, "ask_paise": 1021}}, cutoff
        )
        self.assertEqual(len(closed["fills"]), 1)
        self.assertEqual(closed["fills"][0]["exit_reason"], "mis_cutoff")
        self.assertEqual(closed["open_positions"], 0)
        self.assertEqual(session.decision_engine.daily_entries[SESSION_DATE], 1)

    def test_pause_blocks_entries_but_exit_rules_still_work(self):
        session = build_strategy_session()
        session.run_scan()
        quotes = {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}}
        paused = session.process_quotes(
            quotes, datetime(2026, 12, 15, 10, 0, tzinfo=IST), paused=True,
        )
        self.assertEqual(paused["fills"], [])
        self.assertEqual(paused["open_positions"], 0)
        self.assertIn("PAUSE", [event["kind"] for event in paused["events"]])

        resumed = session.process_quotes(
            quotes, datetime(2026, 12, 15, 10, 1, tzinfo=IST), paused=False,
        )
        self.assertEqual(len(resumed["fills"]), 1)
        self.assertEqual(resumed["open_positions"], 1)

        paused_exit = session.process_quotes(
            {SYMBOL: {"bid_paise": 1110, "ask_paise": 1111}},
            datetime(2026, 12, 15, 10, 2, tzinfo=IST), paused=True,
        )
        self.assertEqual(len(paused_exit["fills"]), 1)
        self.assertEqual(paused_exit["fills"][0]["exit_reason"], "target")
        self.assertEqual(paused_exit["open_positions"], 0)

    def test_strategy_sell_signal_exits_long_and_never_shorts(self):
        session = build_strategy_session()
        session.run_scan()
        session.process_quotes(
            {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}},
            datetime(2026, 12, 15, 10, 0, tzinfo=IST),
        )
        self.assertIn(SYMBOL, session.decision_engine.open_positions)
        sell_signal = {
            "strategy": "vwap", "side": "SELL", "confidence": 0.6,
            "entry_inr": 10.60, "stop_inr": 10.80, "target_inr": 10.20,
            "reason": "Test exit signal", "as_of": SIGNAL_DATE.isoformat(),
            "indicators": {},
        }
        session.last_scan = {"candidates": [{
            "symbol": SYMBOL, "token": TOKEN, "signals": [sell_signal],
        }]}
        # Use a new scan generation so the SELL key is evaluated.
        session._scan_generation += 1
        result = session.process_quotes(
            {SYMBOL: {"bid_paise": 1060, "ask_paise": 1061}},
            datetime(2026, 12, 15, 10, 5, tzinfo=IST),
        )
        self.assertEqual(len(result["fills"]), 1)
        self.assertEqual(result["fills"][0]["side"], "SELL")
        self.assertEqual(result["fills"][0]["exit_reason"], "strategy_exit")
        self.assertEqual(result["open_positions"], 0)

        # A SELL signal with no open position must not open a short.
        session.last_scan = {"candidates": [{
            "symbol": SYMBOL, "token": TOKEN, "signals": [sell_signal],
        }]}
        session._scan_generation += 1
        no_short = session.process_quotes(
            {SYMBOL: {"bid_paise": 1060, "ask_paise": 1061}},
            datetime(2026, 12, 15, 10, 6, tzinfo=IST),
        )
        self.assertEqual(no_short["fills"], [])
        self.assertEqual(no_short["open_positions"], 0)

    def test_stale_candle_entry_block_prevents_new_buy_and_records_rejection(self):
        session = build_strategy_session()
        reason_text = (
            "Stale live minute candles: latest completed bar closed 181.0s "
            "before observation (limit 180s); new PAPER entries blocked."
        )
        session.last_scan = {"candidates": [{
            "symbol": SYMBOL,
            "token": TOKEN,
            "entry_blocked_reason": reason_text,
            "signals": [{
                "strategy": "opening_range", "side": "BUY", "confidence": 0.9,
                "entry_inr": 10.50, "stop_inr": 9.90, "target_inr": 10.90,
                "reason": "Test entry signal", "as_of": SESSION_DATE.isoformat(),
                "indicators": {},
            }],
        }]}
        result = session.process_quotes(
            {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}},
            datetime(2026, 12, 15, 10, 0, tzinfo=IST),
        )
        self.assertEqual(result["fills"], [])
        self.assertEqual(result["open_positions"], 0)
        self.assertEqual(session.decision_engine.open_positions, {})
        self.assertTrue(any(
            f"{SYMBOL} opening_range BUY: {reason_text}" in item
            for item in result["rejections"]
        ))
        self.assertTrue(any(
            event["kind"] == "BLOCK" and reason_text in event["detail"]
            for event in result["events"]
        ))

    def test_stale_scan_does_not_block_stop_or_strategy_sell_exits(self):
        quotes = {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}}
        stale_block = "Stale live minute candles: new PAPER entries blocked."

        # Existing stop/target exit still executes while a stale scan blocks entries.
        stopped_session = build_strategy_session()
        stopped_session.run_scan()
        entered = stopped_session.process_quotes(
            quotes, datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        )
        self.assertEqual(entered["open_positions"], 1)
        stopped_session.last_scan = {"candidates": [{
            "symbol": SYMBOL, "token": TOKEN,
            "entry_blocked_reason": stale_block,
            "signals": [{
                "strategy": "opening_range", "side": "BUY", "confidence": 0.9,
                "entry_inr": 10.50, "stop_inr": 9.90, "target_inr": 10.90,
                "reason": "Stale entry signal", "as_of": SESSION_DATE.isoformat(),
                "indicators": {},
            }],
        }]}
        stopped = stopped_session.process_quotes(
            {SYMBOL: {"bid_paise": 980, "ask_paise": 981}},
            datetime(2026, 12, 15, 10, 2, tzinfo=IST),
        )
        self.assertEqual(len(stopped["fills"]), 1)
        self.assertEqual(stopped["fills"][0]["side"], "SELL")
        self.assertEqual(stopped["fills"][0]["exit_reason"], "stop")
        self.assertEqual(stopped["open_positions"], 0)

        # Strategy SELL exit still executes on a stale candidate scan.
        sell_session = build_strategy_session()
        sell_session.run_scan()
        entered = sell_session.process_quotes(
            quotes, datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        )
        self.assertEqual(entered["open_positions"], 1)
        sell_session.last_scan = {"candidates": [{
            "symbol": SYMBOL, "token": TOKEN,
            "entry_blocked_reason": stale_block,
            "signals": [{
                "strategy": "vwap", "side": "SELL", "confidence": 0.6,
                "entry_inr": 10.60, "stop_inr": 10.80, "target_inr": 10.20,
                "reason": "Test exit signal", "as_of": SIGNAL_DATE.isoformat(),
                "indicators": {},
            }],
        }]}
        sell_session._scan_generation += 1
        sold = sell_session.process_quotes(
            {SYMBOL: {"bid_paise": 1060, "ask_paise": 1061}},
            datetime(2026, 12, 15, 10, 5, tzinfo=IST),
        )
        self.assertEqual(len(sold["fills"]), 1)
        self.assertEqual(sold["fills"][0]["side"], "SELL")
        self.assertEqual(sold["fills"][0]["exit_reason"], "strategy_exit")
        self.assertEqual(sold["open_positions"], 0)

    def test_incomplete_session_scan_produces_no_signals_to_trade(self):
        cache = FakeCache(minute=minute_candles(drop={370, 371, 372, 373, 374}))
        session = build_strategy_session(cache=cache)
        scan = session.run_scan()
        candidate = scan["candidates"][0]
        self.assertIn("Incomplete minute session", candidate["rejection_reason"])
        self.assertEqual(candidate["signals"], [])
        result = session.process_quotes(
            {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}},
            datetime(2026, 12, 15, 10, 0, tzinfo=IST),
        )
        self.assertEqual(result["fills"], [])
        self.assertEqual(result["open_positions"], 0)

    def test_process_quotes_skips_malformed_quotes_without_error_or_fills(self):
        bad_quotes = [
            {},
            {SYMBOL: {}},
            {SYMBOL: {"bid_paise": None, "ask_paise": 1050}},
            {SYMBOL: {"bid_paise": 1049, "ask_paise": None}},
            {SYMBOL: {"bid_paise": "abc", "ask_paise": "xyz"}},
            {SYMBOL: {"bid_paise": True, "ask_paise": True}},
            {SYMBOL: {"bid_paise": 0, "ask_paise": 0}},
            {SYMBOL: {"bid_paise": -1, "ask_paise": -2}},
            {SYMBOL: {"bid_paise": 1049.5, "ask_paise": 1050}},
            {SYMBOL: {"bid_paise": 1050, "ask_paise": 1049}},
            {SYMBOL: {"bid_paise": {"value": 1049}, "ask_paise": [1050]}},
            {SYMBOL: "not-a-quote"},
            {SYMBOL: None},
            None,
        ]
        now = datetime(2026, 12, 15, 10, 0, tzinfo=IST)
        session = build_strategy_session()
        session.run_scan()
        for quotes in bad_quotes:
            with self.subTest(quotes=quotes):
                result = session.process_quotes(quotes, now)
                self.assertEqual(result["fills"], [])
                self.assertEqual(result["open_positions"], 0)
                self.assertEqual(session.decision_engine.open_positions, {})
                self.assertEqual(
                    session.decision_engine.cash_paise,
                    session.decision_engine.starting_capital_paise,
                )

        # Malformed quotes did not consume the actionable signal.
        entered = session.process_quotes(
            {SYMBOL: {"bid_paise": 1049, "ask_paise": 1050}}, now
        )
        self.assertEqual(len(entered["fills"]), 1)
        self.assertEqual(entered["open_positions"], 1)

        # An open position is held (never priced or stopped) on malformed quotes.
        for quotes in bad_quotes:
            with self.subTest(open_position_quotes=quotes):
                result = session.process_quotes(quotes, now)
                self.assertEqual(result["fills"], [])
                self.assertEqual(result["open_positions"], 1)
                self.assertIn(SYMBOL, session.decision_engine.open_positions)


class TestLiveSignalFeed(unittest.TestCase):
    def test_live_watchlist_evaluates_todays_bars_without_cache(self):
        cache = FakeCache(minute=[])  # proves live mode never needs cached minute bars
        calls = []

        def live_candles(symbol, token, trade_date):
            calls.append((symbol, token, trade_date))
            bars = minute_candles(symbol, token, trade_date)
            return bars, {
                "source": "test_live_read_only",
                "observed_at": "2026-12-15T04:30:00+00:00",
                "trade_date": trade_date.isoformat(),
                "bar_count": len(bars),
                "skipped_rows": 0,
                "cache_written": False,
                "holdout_touched": False,
            }

        feed = StrategySignalFeed(
            cache,
            instruments_fixture(),
            strategies=["opening_range", "momentum", "vwap"],
            as_of=SESSION_DATE,
            signal_mode="live",
            live_candles=live_candles,
            live_symbols=[SYMBOL],
        )
        scan = feed.scan()
        self.assertEqual(calls, [(SYMBOL, TOKEN, SESSION_DATE)])
        self.assertEqual(scan["signal_mode"], "live")
        self.assertEqual(scan["data_source"], "live_read_only")
        self.assertEqual(scan["selection_source"], "live_watchlist")
        self.assertEqual(scan["as_of"], SESSION_DATE.isoformat())
        self.assertEqual(scan["sampled_symbols"], [SYMBOL])
        self.assertEqual(scan["evaluated_count"], 1)
        candidate = scan["candidates"][0]
        self.assertIsNone(candidate["rejection_reason"])
        self.assertEqual(candidate["data_source"], "test_live_read_only")
        self.assertEqual(candidate["candle_count"], 375)
        self.assertEqual(candidate["expected_bars"], 0)
        self.assertFalse(candidate["provenance"]["cache_written"])
        self.assertFalse(candidate["provenance"]["holdout_touched"])
        signals = {item["strategy"]: item["side"] for item in candidate["signals"]}
        self.assertEqual(signals, {
            "opening_range": "BUY", "momentum": "BUY", "vwap": "HOLD",
        })

    def test_live_provider_failure_is_recorded_without_fabricated_signals(self):
        def failing(symbol, token, trade_date):
            raise RuntimeError("rate limited")

        feed = StrategySignalFeed(
            FakeCache(minute=[]), instruments_fixture(), as_of=SESSION_DATE,
            signal_mode="live", live_candles=failing, live_symbols=[SYMBOL],
        )
        scan = feed.scan()
        candidate = scan["candidates"][0]
        self.assertEqual(candidate["signals"], [])
        self.assertIn("Live market data unavailable", candidate["rejection_reason"])
        self.assertEqual(candidate["data_source"], "live_unavailable")
        self.assertEqual(candidate["candle_count"], 0)
        self.assertFalse(candidate["provenance"]["cache_written"])
        self.assertIn("rate limited", candidate["provenance"]["error"])

    def test_live_short_history_returns_hold_without_rejection(self):
        short = minute_candles(trade_date=SESSION_DATE)[:5]

        feed = StrategySignalFeed(
            FakeCache(minute=[]), instruments_fixture(), as_of=SESSION_DATE,
            signal_mode="live",
            live_candles=lambda symbol, token, day: (short, {"source": "test_live_read_only"}),
            live_symbols=[SYMBOL],
        )
        scan = feed.scan()
        candidate = scan["candidates"][0]
        self.assertIsNone(candidate["rejection_reason"])
        self.assertEqual(candidate["candle_count"], 5)
        self.assertEqual({item["side"] for item in candidate["signals"]}, {"HOLD"})
        self.assertTrue(all(item["reason"] for item in candidate["signals"]))

    def test_live_freshness_boundary_and_stale_entry_block_evidence(self):
        bars = minute_candles(trade_date=SESSION_DATE)
        last_close = bars[-1].trade_timestamp + timedelta(minutes=1)

        def feed_at(observed: datetime, *, limit: int = 180):
            return StrategySignalFeed(
                FakeCache(minute=[]), instruments_fixture(),
                strategies=["opening_range", "momentum", "vwap"],
                as_of=SESSION_DATE, signal_mode="live",
                live_candles=lambda symbol, token, day: (bars, {
                    "source": "test_live_read_only",
                    "observed_at": observed.astimezone(UTC).isoformat(),
                }),
                live_symbols=[SYMBOL],
                max_candle_age_seconds=limit,
            )

        fresh_scan = feed_at(last_close + timedelta(seconds=180)).scan()
        fresh = fresh_scan["candidates"][0]
        self.assertIsNone(fresh["entry_blocked_reason"])
        self.assertTrue(fresh["provenance"]["candles_fresh"])
        self.assertEqual(fresh["provenance"]["candle_age_seconds"], 180.0)
        self.assertEqual(fresh["provenance"]["max_candle_age_seconds"], 180)
        self.assertEqual(
            fresh["provenance"]["latest_completed_bar_at"],
            last_close.astimezone(IST).isoformat(),
        )
        self.assertTrue(all(
            "entry_blocked_reason" not in item
            for item in fresh["signals"] if item["side"] == "BUY"
        ))

        stale_scan = feed_at(last_close + timedelta(seconds=181)).scan()
        stale = stale_scan["candidates"][0]
        self.assertIsNone(stale["rejection_reason"])
        self.assertIn("Stale live minute candles", stale["entry_blocked_reason"])
        self.assertIn("181.0s", stale["entry_blocked_reason"])
        self.assertIn("limit 180s", stale["entry_blocked_reason"])
        self.assertFalse(stale["provenance"]["candles_fresh"])
        self.assertEqual(stale["provenance"]["candle_age_seconds"], 181.0)
        self.assertEqual(stale["provenance"]["max_candle_age_seconds"], 180)
        buy_signals = [item for item in stale["signals"] if item["side"] == "BUY"]
        self.assertEqual({item["strategy"] for item in buy_signals},
                         {"opening_range", "momentum"})
        self.assertTrue(all(
            item["entry_blocked_reason"] == stale["entry_blocked_reason"]
            for item in buy_signals
        ))
        self.assertTrue(all(
            "entry_blocked_reason" not in item
            for item in stale["signals"] if item["side"] != "BUY"
        ))

    def test_live_freshness_fails_closed_on_missing_invalid_or_incomplete_bars(self):
        bars = minute_candles(trade_date=SESSION_DATE)
        cases = [
            ({}, "observation time is missing"),
            ({"observed_at": "not-a-timestamp"}, "observation time is invalid"),
            ({"observed_at": "2026-12-15T10:00:00"}, "observation time is invalid"),
            ({"observed_at": "2026-12-15T03:45:30+00:00"}, "no minute bar had completed"),
        ]
        for provenance, expected in cases:
            with self.subTest(provenance=provenance):
                feed = StrategySignalFeed(
                    FakeCache(minute=[]), instruments_fixture(),
                    as_of=SESSION_DATE, signal_mode="live",
                    live_candles=lambda symbol, token, day, p=provenance: (
                        bars, {"source": "test_live_read_only", **p}
                    ),
                    live_symbols=[SYMBOL],
                )
                candidate = feed.scan()["candidates"][0]
                self.assertIn(expected, candidate["entry_blocked_reason"])
                self.assertFalse(candidate["provenance"]["candles_fresh"])
                self.assertIsNone(candidate["provenance"]["candle_age_seconds"])
                self.assertTrue(all(
                    item["entry_blocked_reason"] == candidate["entry_blocked_reason"]
                    for item in candidate["signals"] if item["side"] == "BUY"
                ))

    def test_live_freshness_ignores_unfinished_latest_bar(self):
        bars = minute_candles(trade_date=SESSION_DATE)[:61]  # 09:15..10:15
        observed = datetime(2026, 12, 15, 10, 15, 30, tzinfo=IST)
        feed = StrategySignalFeed(
            FakeCache(minute=[]), instruments_fixture(),
            as_of=SESSION_DATE, signal_mode="live",
            live_candles=lambda symbol, token, day: (bars, {
                "source": "test_live_read_only",
                "observed_at": observed.astimezone(UTC).isoformat(),
            }),
            live_symbols=[SYMBOL],
        )
        candidate = feed.scan()["candidates"][0]
        self.assertIsNone(candidate["entry_blocked_reason"])
        self.assertEqual(candidate["provenance"]["candle_age_seconds"], 30.0)
        self.assertEqual(
            candidate["provenance"]["latest_completed_bar_at"],
            "2026-12-15T10:15:00+05:30",
        )

    def test_live_configuration_requires_provider(self):
        with self.assertRaisesRegex(ValueError, "live candle provider"):
            StrategySignalFeed(
                FakeCache(), instruments_fixture(), as_of=SESSION_DATE,
                signal_mode="live", live_candles=None, live_symbols=[SYMBOL],
            )
        with self.assertRaisesRegex(ValueError, "max_candle_age_seconds"):
            StrategySignalFeed(
                FakeCache(), instruments_fixture(), as_of=SESSION_DATE,
                signal_mode="live", live_candles=lambda *_: ([], {}),
                live_symbols=[SYMBOL], max_candle_age_seconds=0,
            )


class TestSafeguards(unittest.TestCase):
    def test_strategy_modules_have_no_broker_or_live_order_calls(self):
        for name in ("strategy_bridge.py", "controller.py"):
            source = (ROOT / "backend/execution/paper" / name).read_text(encoding="utf-8")
            self.assertNotIn("place_order", source)
            self.assertNotIn("enable_live", source)
            self.assertNotIn("from kotak", source)
            self.assertNotIn("import kotak", source)
        controller = (ROOT / "backend/execution/paper/controller.py").read_text(encoding="utf-8")
        self.assertIn("PAPER only", controller)

    def test_decision_engine_never_exposes_broker_handles(self):
        engine = make_engine()
        self.assertFalse(hasattr(engine, "broker"))
        self.assertFalse(hasattr(engine, "gateway"))
        self.assertFalse(hasattr(engine, "place_order"))


if __name__ == "__main__":
    unittest.main()
