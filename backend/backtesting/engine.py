"""Historical replay and backtesting for NSE intraday strategies.

Replays cached intraday candles day-by-day, applies strategy signals, simulates
fills with slippage and applies NSE transaction charges via
``accounting.estimate_charges``. Tracks the equity curve, drawdown, win rate
and average R over completed round trips.

Execution model (realistic, causal)
-----------------------------------
* A signal fired on bar t uses only candles up to and including t (no
  look-ahead). Entry is at the *next* executable bar's open (the bar after the
  signal bar closes), plus adverse slippage. A signal on the last available bar
  cannot be entered (no executable bar remains).
* The position is held and resolved on subsequent bars. For each subsequent
  bar, the stop is checked before the target (conservative: a bar that touches
  both counts as the stop). If the bar's open gaps past the stop, the fill is
  at the gap price (worse than the stop), modelling slippage on gap openings.
  Exit fills also incur adverse slippage.
* If neither stop nor target is hit by the MIS square-off cutoff (15:05 IST),
  the position is force-closed at the last bar before the cutoff. Under MIS,
  positions must not carry overnight and must be squared off by the broker
  cutoff, not at the regular market close (15:30 IST).
* Positions are rejected when the computed quantity is zero (no minimum share
  is forced). Capital is reserved for all open positions so concurrent entries
  cannot double-spend equity. At most one entry per symbol per session is
  taken (no pyramiding or same-session re-entry).

Look-ahead bias is prevented: all decisions use only data available at or
before the decision bar. The holdout window (default 2026-12-04) is excluded
from backtesting and reserved for untouched evaluation; reads are bounded
before the cutoff and the cutoff cannot be moved later for a training run.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Mapping, Optional, Sequence

from backend.accounting.charges import estimate_charges
from backend.core.market_time import NSE_CALENDAR, current_trading_date, MIS_BROKER_CUTOFF
from backend.market_data.cache import (
    Candle,
    HistoricalCache,
    SESSION_OPEN,
    SESSION_CLOSE,
    _session_bounds,
    paise,
)
from backend.core.market_time import IST
from backend.strategies.registry import Signal, Strategy, load_strategy

# Side mapping for the NSE charge estimator, which accepts "B"/"S" (not "BUY"/"SELL").
SIDE_TO_CHARGE = {"BUY": "B", "SELL": "S"}

DEFAULT_SLIPPAGE_BPS = 5  # 0.05% adverse slippage per fill
DEFAULT_HOLDOUT_FROM = date(2026, 12, 4)  # NSE holdout: reserved for evaluation

# MIS positions must be squared off by the broker cutoff, not at market close.
# The broker cutoff (15:05 IST) is earlier than the regular session close (15:30 IST).
MIS_SQUARE_OFF_TIME = MIS_BROKER_CUTOFF  # 15:05 IST


@dataclass
class Fill:
    """One simulated fill leg (entry or exit of a trade)."""

    trade_date: date
    symbol: str
    side: str  # "BUY" | "SELL" (execution side of this leg)
    quantity: int
    price_paise: int
    fee_paise: int
    pnl_paise: int  # full trade P&L is carried on the exit leg; entry legs carry 0
    reason: str
    strategy: str
    signal_confidence: float
    exit_reason: Optional[str] = None  # "entry" | "stop" | "target" | "mis_cutoff"


@dataclass
class RoundTrip:
    """A completed entry+exit pair used for performance metrics."""

    symbol: str
    entry_date: date
    exit_date: date
    side: str
    quantity: int
    entry_price_paise: int
    exit_price_paise: int
    entry_fee_paise: int
    exit_fee_paise: int
    pnl_paise: int
    exit_reason: str
    strategy: str


@dataclass
class BacktestResult:
    """Complete backtest output."""

    strategy: str
    config: dict
    as_of: str
    from_date: date
    to_date: date
    holdout_from: date
    days_tested: int
    fills: list[Fill]
    round_trips: list[RoundTrip]
    equity_curve: list[dict]  # {date, equity_paise}
    starting_equity_paise: int
    ending_equity_paise: int
    total_pnl_paise: int
    total_fees_paise: int
    win_rate: float
    avg_r: Optional[float]
    max_drawdown_paise: int
    max_drawdown_pct: float
    trades: int  # completed round trips
    winning_trades: int
    losing_trades: int

    def to_dict(self) -> dict:
        return {
            "strategy": self.strategy,
            "config": self.config,
            "as_of": self.as_of,
            "from_date": self.from_date.isoformat(),
            "to_date": self.to_date.isoformat(),
            "holdout_from": self.holdout_from.isoformat(),
            "days_tested": self.days_tested,
            "starting_equity_inr": round(self.starting_equity_paise / 100.0, 2),
            "ending_equity_inr": round(self.ending_equity_paise / 100.0, 2),
            "total_pnl_inr": round(self.total_pnl_paise / 100.0, 2),
            "total_fees_inr": round(self.total_fees_paise / 100.0, 2),
            "win_rate": round(self.win_rate, 4),
            "avg_r": round(self.avg_r, 4) if self.avg_r is not None else None,
            "max_drawdown_inr": round(self.max_drawdown_paise / 100.0, 2),
            "max_drawdown_pct": round(self.max_drawdown_pct, 4),
            "trades": self.trades,
            "winning_trades": self.winning_trades,
            "losing_trades": self.losing_trades,
            "fills": [
                {
                    "trade_date": f.trade_date.isoformat(),
                    "symbol": f.symbol,
                    "side": f.side,
                    "quantity": f.quantity,
                    "price_inr": round(f.price_paise / 100.0, 2),
                    "fee_inr": round(f.fee_paise / 100.0, 2),
                    "pnl_inr": round(f.pnl_paise / 100.0, 2),
                    "reason": f.reason,
                    "exit_reason": f.exit_reason,
                    "strategy": f.strategy,
                    "signal_confidence": f.signal_confidence,
                }
                for f in self.fills
            ],
            "round_trips": [
                {
                    "symbol": r.symbol,
                    "entry_date": r.entry_date.isoformat(),
                    "exit_date": r.exit_date.isoformat(),
                    "side": r.side,
                    "quantity": r.quantity,
                    "entry_price_inr": round(r.entry_price_paise / 100.0, 2),
                    "exit_price_inr": round(r.exit_price_paise / 100.0, 2),
                    "entry_fee_inr": round(r.entry_fee_paise / 100.0, 2),
                    "exit_fee_inr": round(r.exit_fee_paise / 100.0, 2),
                    "pnl_inr": round(r.pnl_paise / 100.0, 2),
                    "exit_reason": r.exit_reason,
                    "strategy": r.strategy,
                }
                for r in self.round_trips
            ],
            "equity_curve": [
                {"date": p["date"].isoformat() if hasattr(p["date"], "isoformat")
                 else str(p["date"]), "equity_inr": round(p["equity_paise"] / 100.0, 2)}
                for p in self.equity_curve
            ],
        }


@dataclass
class _OpenPosition:
    """An in-flight backtest position awaiting stop/target/MIS-cutoff exit."""

    symbol: str
    token: str
    side: str
    quantity: int
    entry_price_paise: int
    entry_date: date
    stop_paise: Optional[int]
    target_paise: Optional[int]
    fee_entry_paise: int
    risk_per_share_paise: int
    strategy: str
    signal_confidence: float
    signal_reason: str
    entry_timestamp: Optional[datetime] = None


class Backtester:
    """Day-by-day historical backtester for NSE intraday strategies."""

    def __init__(
        self,
        cache: HistoricalCache,
        instruments: Mapping[str, dict],
        strategy: Strategy,
        *,
        starting_equity_inr: float = 100000.0,
        slippage_bps: int = DEFAULT_SLIPPAGE_BPS,
        max_position_inr: float = 10000.0,
        risk_per_trade_inr: float = 1000.0,
        product: str = "MIS",
        holdout_from: Optional[date] = None,
    ):
        self.cache = cache
        self.instruments = dict(instruments)
        self.strategy = strategy
        self.starting_equity_paise = paise(starting_equity_inr)
        self.slippage_bps = slippage_bps
        self.max_position_inr = max_position_inr
        self.risk_per_trade_inr = risk_per_trade_inr
        self.product = product
        # Holdout reserved for untouched evaluation. The cutoff cannot be moved
        # later than the reserved date for training runs. Only explicit
        # evaluation runs (not training) may use a later cutoff, and those are
        # identified by passing a flag — not silently accepted.
        if holdout_from is not None and holdout_from > DEFAULT_HOLDOUT_FROM:
            raise ValueError(
                f"holdout_from {holdout_from.isoformat()} is later than the "
                f"reserved date {DEFAULT_HOLDOUT_FROM.isoformat()}. The holdout "
                "cutoff cannot be moved later for training runs. Use "
                "run_evaluation() for holdout evaluation."
            )
        self.holdout_from = holdout_from or DEFAULT_HOLDOUT_FROM

    def _apply_slippage(self, price_paise: int, side: str) -> int:
        """Apply adverse slippage: buys fill higher, sells fill lower."""
        if self.slippage_bps <= 0:
            return price_paise
        factor = 1 + (self.slippage_bps / 10000.0) if side == "BUY" else 1 - (
            self.slippage_bps / 10000.0
        )
        return max(1, int(price_paise * factor))

    @staticmethod
    def _is_intraday_candle(candle: Candle) -> bool:
        """Check if a candle is an intraday bar within the NSE session.

        A valid intraday bar must have a timestamp within the NSE session
        (09:15-15:30 IST = 03:45-10:00 UTC). Daily bars (00:00 UTC) and bars
        outside session hours are rejected.
        """
        ts_utc = candle.trade_timestamp.astimezone(IST)
        session_time = ts_utc.time()
        # Must be within session hours (inclusive of open, exclusive of close).
        if session_time < SESSION_OPEN or session_time >= SESSION_CLOSE:
            return False
        # Reject daily bars (midnight UTC).
        if candle.trade_timestamp.hour == 0 and candle.trade_timestamp.minute == 0:
            return False
        return True

    def _validate_intraday_candles(self, candles: list[Candle]) -> bool:
        """Validate that candles are intraday bars from a single session.

        Every bar must be within NSE session hours and all bars must belong
        to the same trading date. Returns True if all candles are valid.
        """
        if not candles:
            return False
        first_date = candles[0].trade_date
        for c in candles:
            if not self._is_intraday_candle(c):
                return False
            if c.trade_date != first_date:
                return False
        return True

    def _estimate_fee_paise(self, price_paise: int, side: str, quantity: int) -> int:
        """Estimated NSE transaction charges for one fill, in paise.

        The charge estimator accepts "B"/"S", so the signal side is mapped.
        """
        price_inr = price_paise / 100.0
        charge_side = SIDE_TO_CHARGE.get(side, side)
        charges = estimate_charges(self.product, charge_side, price_inr, quantity)
        return paise(charges["total"])

    def _size_position(self, entry_paise: int, stop_paise: Optional[int],
                       available_equity_paise: int) -> Optional[int]:
        """Return the whole-share quantity, or None if it cannot be sized.

        Zero is a valid outcome (risk/position/equity limit too small) and is
        not forced up to one share.
        """
        if stop_paise is None or stop_paise <= 0:
            return None
        risk_per_share = abs(entry_paise - stop_paise)
        if risk_per_share <= 0:
            return None
        max_qty_by_risk = int(self.risk_per_trade_inr * 100 / risk_per_share)
        max_qty_by_position = int(self.max_position_inr * 100 / entry_paise)
        max_qty_by_equity = int(available_equity_paise / entry_paise)
        quantity = min(max_qty_by_risk, max_qty_by_position, max_qty_by_equity)
        if quantity <= 0:
            return None
        return quantity

    def _reserve_capital(self, open_positions: dict[str, _OpenPosition],
                         current_price_paise: int) -> int:
        """Return equity reserved by open positions.

        Uses each position's own entry price to compute the reserved capital,
        which is more accurate than using a single current price for all positions.
        """
        reserved = 0
        for position in open_positions.values():
            # Reserve the original entry cost (quantity * entry price) for each position.
            reserved += position.quantity * position.entry_price_paise
        return reserved

    def _resolve_exit(self, position: _OpenPosition, bar: Candle) -> Optional[tuple[int, int, str]]:
        """Evaluate stop/target on one subsequent bar.

        Returns (exit_price_paise, fee_exit_paise, exit_reason) or None if the
        position survives the bar. Stop is checked before the target; a gap
        through the stop fills at the gap price. Adverse slippage is applied to
        exit fills (buys fill higher, sells fill lower).
        """
        charge_side = "S" if position.side == "BUY" else "B"
        # The closing fill is a SELL for a long position and a BUY for a short;
        # adverse slippage moves each fill against the position.
        exit_slippage_side = "SELL" if position.side == "BUY" else "BUY"
        if position.side == "BUY":
            # Gap down through stop: fill at open (worse than stop), then apply
            # adverse exit slippage.
            if bar.low <= position.stop_paise:
                exit_price = min(bar.open, position.stop_paise)
                exit_price = max(1, self._apply_slippage(exit_price, exit_slippage_side))
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "stop"
            if bar.high >= position.target_paise:
                exit_price = self._apply_slippage(position.target_paise, exit_slippage_side)
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "target"
        else:  # SELL
            # Gap up through stop: fill at open (worse than stop), then apply
            # adverse exit slippage.
            if bar.high >= position.stop_paise:
                exit_price = max(bar.open, position.stop_paise)
                exit_price = max(1, self._apply_slippage(exit_price, exit_slippage_side))
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "stop"
            if bar.low <= position.target_paise:
                exit_price = self._apply_slippage(position.target_paise, exit_slippage_side)
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "target"
        return None

    def _mis_exit_price(self, position: _OpenPosition, bar: Candle) -> int:
        """Forced MIS square-off price with adverse exit slippage."""
        exit_slippage_side = "SELL" if position.side == "BUY" else "BUY"
        return self._apply_slippage(bar.close, exit_slippage_side)

    @staticmethod
    def _is_after_mis_cutoff(bar: Candle) -> bool:
        """Check if a bar's timestamp is at or after the MIS square-off cutoff.

        MIS positions must be squared off by the broker cutoff (15:05 IST),
        not at the regular market close (15:30 IST).
        """
        ts_ist = bar.trade_timestamp.astimezone(IST)
        return ts_ist.time() >= MIS_SQUARE_OFF_TIME

    def _find_square_off_bar(self, session_bars: list[Candle]) -> Optional[Candle]:
        """Find the last bar before the MIS square-off cutoff.

        Returns the last bar whose timestamp is before MIS_SQUARE_OFF_TIME,
        or None if no such bar exists (all bars are after cutoff).
        """
        candidates = [b for b in session_bars if not self._is_after_mis_cutoff(b)]
        return candidates[-1] if candidates else None

    def run(
        self,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> BacktestResult:
        """Run the backtest over [from_date, to_date] for all instruments.

        Days in the holdout window (>= holdout_from) are excluded from
        backtesting and reserved for untouched evaluation. Reads are bounded
        before the holdout cutoff; the cutoff cannot be moved later for a
        training run.
        """
        # Enforce holdout: never read candles at or after the cutoff.
        effective_holdout = self.holdout_from
        to_date = to_date or current_trading_date()
        if to_date >= effective_holdout:
            raise ValueError(
                f"to_date {to_date.isoformat()} is at or after the holdout cutoff "
                f"{effective_holdout.isoformat()}; holdout data is reserved for "
                "untouched evaluation."
            )
        from_date = from_date or (to_date - timedelta(days=180))
        if from_date > to_date:
            raise ValueError("from_date must be <= to_date")
        if from_date >= effective_holdout:
            raise ValueError(
                f"from_date {from_date.isoformat()} is at or after the holdout cutoff "
                f"{effective_holdout.isoformat()}."
            )

        # Load intraday candles (timestamped) for all symbols up to to_date.
        # Use IST-derived UTC bounds so the first day's session is fully included.
        candles_by_symbol: dict[str, list[Candle]] = {}
        for token, instrument in self.instruments.items():
            symbol = instrument["symbol"]
            # Derive UTC bounds from IST session times for from_date and to_date.
            open_ts, _ = _session_bounds(from_date)
            _, close_ts = _session_bounds(to_date)
            candles = self.cache.load_candles(
                symbol, token,
                from_timestamp=open_ts,
                to_timestamp=close_ts,
            )
            # Validate that loaded candles are proper intraday bars.
            valid = []
            for c in candles:
                if self._is_intraday_candle(c):
                    valid.append(c)
            candles_by_symbol[symbol] = valid
        for symbol in candles_by_symbol:
            candles_by_symbol[symbol].sort(key=lambda c: c.trade_timestamp)

        # All testable dates (NSE trading days, strictly before holdout), sorted.
        test_dates = []
        d = from_date
        while d <= to_date:
            if NSE_CALENDAR.is_trading_day(d) and d < effective_holdout:
                test_dates.append(d)
            d += timedelta(days=1)

        equity_paise = self.starting_equity_paise
        fills: list[Fill] = []
        round_trips: list[RoundTrip] = []
        equity_curve: list[dict] = []
        open_positions: dict[str, _OpenPosition] = {}  # symbol -> position
        open_entry_fills: dict[str, Fill] = {}  # symbol -> entry fill (for round trip)
        peak = equity_paise
        max_drawdown_paise = 0

        def _close_position(position, exit_price, exit_reason, trade_date, day_pnl):
            """Close an open position, recording fills and round trip."""
            exit_side = "SELL" if position.side == "BUY" else "BUY"
            charge_side = "S" if position.side == "BUY" else "B"
            fee_exit = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
            if position.side == "BUY":
                pnl = position.quantity * (exit_price - position.entry_price_paise) \
                    - position.fee_entry_paise - fee_exit
            else:
                pnl = position.quantity * (position.entry_price_paise - exit_price) \
                    - position.fee_entry_paise - fee_exit
            fills.append(Fill(
                trade_date=trade_date,
                symbol=position.symbol,
                side=exit_side,
                quantity=position.quantity,
                price_paise=exit_price,
                fee_paise=fee_exit,
                pnl_paise=pnl,
                reason=position.signal_reason,
                strategy=position.strategy,
                signal_confidence=position.signal_confidence,
                exit_reason=exit_reason,
            ))
            open_entry_fills.pop(position.symbol, None)
            round_trips.append(RoundTrip(
                symbol=position.symbol,
                entry_date=position.entry_date,
                exit_date=trade_date,
                side=position.side,
                quantity=position.quantity,
                entry_price_paise=position.entry_price_paise,
                exit_price_paise=exit_price,
                entry_fee_paise=position.fee_entry_paise,
                exit_fee_paise=fee_exit,
                pnl_paise=pnl,
                exit_reason=exit_reason,
                strategy=position.strategy,
            ))
            return pnl

        for trade_date in test_dates:
            day_pnl = 0
            # Process each symbol's bars in timestamp order for this session.
            # This ensures exits are resolved bar-by-bar and entries use the
            # next bar within the *same* session (never the next session).
            for token, instrument in self.instruments.items():
                symbol = instrument["symbol"]
                bars = candles_by_symbol.get(symbol, [])
                session_bars = [b for b in bars if b.trade_date == trade_date]
                if not session_bars:
                    continue

                # Walk the session bar by bar. A signal on completed bar i is
                # entered at bar i+1's open (never the same bar, never the next
                # session). Exits resolve on subsequent bars; any position still
                # open at the last pre-cutoff bar is squared off there.
                session_bars = sorted(session_bars, key=lambda b: b.trade_timestamp)
                history = [b for b in bars if b.trade_date < trade_date]
                pending_signal: Optional[Signal] = None
                entered_today = False
                for index, bar in enumerate(session_bars):
                    # 1. Execute an entry signalled by the previous completed bar.
                    if pending_signal is not None:
                        sig = pending_signal
                        pending_signal = None
                        if symbol not in open_positions and not self._is_after_mis_cutoff(bar):
                            reserved = self._reserve_capital(open_positions, bar.open)
                            available_equity = equity_paise + day_pnl - reserved
                            quantity = self._size_position(sig.entry_paise, sig.stop_paise,
                                                           available_equity)
                            if quantity is not None:
                                entry_price = self._apply_slippage(bar.open, sig.side)
                                fee_entry = self._estimate_fee_paise(entry_price, sig.side, quantity)
                                cost = quantity * entry_price + fee_entry
                                if cost <= available_equity:
                                    entry_fill = Fill(
                                        trade_date=bar.trade_date,
                                        symbol=symbol,
                                        side=sig.side,
                                        quantity=quantity,
                                        price_paise=entry_price,
                                        fee_paise=fee_entry,
                                        pnl_paise=0,
                                        reason=sig.reason,
                                        strategy=self.strategy.name,
                                        signal_confidence=sig.confidence,
                                        exit_reason="entry",
                                    )
                                    fills.append(entry_fill)
                                    open_positions[symbol] = _OpenPosition(
                                        symbol=symbol, token=token, side=sig.side,
                                        quantity=quantity, entry_price_paise=entry_price,
                                        entry_date=bar.trade_date, stop_paise=sig.stop_paise,
                                        target_paise=sig.target_paise,
                                        fee_entry_paise=fee_entry, risk_per_share_paise=abs(
                                            sig.entry_paise - sig.stop_paise),
                                        strategy=self.strategy.name,
                                        signal_confidence=sig.confidence,
                                        signal_reason=sig.reason,
                                        entry_timestamp=bar.trade_timestamp,
                                    )
                                    open_entry_fills[symbol] = entry_fill
                                    entered_today = True

                    # 2. Resolve exits on pre-cutoff bars after the entry bar.
                    if symbol in open_positions and not self._is_after_mis_cutoff(bar):
                        position = open_positions[symbol]
                        if position.entry_timestamp != bar.trade_timestamp:
                            result = self._resolve_exit(position, bar)
                            if result is not None:
                                exit_price, _, exit_reason = result
                                pnl = _close_position(position, exit_price, exit_reason,
                                                      trade_date, day_pnl)
                                day_pnl += pnl
                                del open_positions[symbol]

                    # 3. Force-close at the last pre-cutoff bar of the session.
                    if symbol in open_positions and not self._is_after_mis_cutoff(bar):
                        if not any(not self._is_after_mis_cutoff(b)
                                   for b in session_bars[index + 1:]):
                            position = open_positions[symbol]
                            pnl = _close_position(position, self._mis_exit_price(position, bar),
                                                  "mis_cutoff", trade_date, day_pnl)
                            day_pnl += pnl
                            del open_positions[symbol]

                    # 4. Evaluate the strategy on completed bar i; any actionable
                    # signal can only be entered on bar i+1 within this session.
                    history.append(bar)
                    if (symbol not in open_positions and not entered_today
                            and index + 1 < len(session_bars)
                            and not self._is_after_mis_cutoff(session_bars[index + 1])
                            and len(history) >= self.strategy.min_candles):
                        sig = self.strategy.signal(symbol, token, history, trade_date)
                        if (sig.side in ("BUY", "SELL") and sig.entry_paise
                                and sig.stop_paise):
                            pending_signal = sig

                if symbol in open_positions:
                    # Safety net for a carried position in a session with no
                    # pre-cutoff bars: square off at the last available bar.
                    position = open_positions[symbol]
                    square_off_bar = self._find_square_off_bar(session_bars) \
                        or session_bars[-1]
                    pnl = _close_position(position, self._mis_exit_price(position, square_off_bar),
                                          "mis_cutoff", trade_date, day_pnl)
                    day_pnl += pnl
                    del open_positions[symbol]

            equity_paise += day_pnl
            if equity_paise > peak:
                peak = equity_paise
            drawdown = peak - equity_paise
            if drawdown > max_drawdown_paise:
                max_drawdown_paise = drawdown
            equity_curve.append({"date": trade_date, "equity_paise": equity_paise})

        # Force-close any still-open positions at the MIS square-off cutoff.
        # Under MIS, positions must not carry overnight and must be squared
        # off by the broker cutoff (15:05 IST).
        for symbol in list(open_positions):
            position = open_positions[symbol]
            bars = candles_by_symbol.get(symbol, [])
            last_bars = [b for b in bars if b.trade_date <= to_date]
            if not last_bars:
                continue
            # Find the last bar before MIS cutoff on the last available date.
            last_date_bars = [b for b in last_bars if b.trade_date == last_bars[-1].trade_date]
            square_off_bar = self._find_square_off_bar(last_date_bars)
            if square_off_bar is None:
                square_off_bar = last_bars[-1]
            pnl = _close_position(position, self._mis_exit_price(position, square_off_bar),
                                  "mis_cutoff", square_off_bar.trade_date, 0)
            del open_positions[symbol]

        # Aggregate stats over completed round trips (not fill legs).
        total_pnl = sum(r.pnl_paise for r in round_trips)
        total_fees = sum(r.entry_fee_paise + r.exit_fee_paise for r in round_trips)
        trades = len(round_trips)
        winning = sum(1 for r in round_trips if r.pnl_paise > 0)
        losing = sum(1 for r in round_trips if r.pnl_paise < 0)
        win_rate = (winning / trades) if trades else 0.0

        risk_inr = self.risk_per_trade_inr
        avg_r = None
        if trades and risk_inr > 0:
            avg_r = sum(r.pnl_paise / 100.0 for r in round_trips) / trades / risk_inr

        max_drawdown_pct = (max_drawdown_paise / self.starting_equity_paise * 100.0
                            if self.starting_equity_paise else 0.0)

        return BacktestResult(
            strategy=self.strategy.name,
            config={
                "slippage_bps": self.slippage_bps,
                "max_position_inr": self.max_position_inr,
                "risk_per_trade_inr": self.risk_per_trade_inr,
                "product": self.product,
                "starting_equity_inr": self.starting_equity_paise / 100.0,
                "holdout_from": self.holdout_from.isoformat(),
            },
            as_of=datetime.now(IST).isoformat(),
            from_date=from_date,
            to_date=to_date,
            holdout_from=self.holdout_from,
            days_tested=len(test_dates),
            fills=fills,
            round_trips=round_trips,
            equity_curve=equity_curve,
            starting_equity_paise=self.starting_equity_paise,
            ending_equity_paise=equity_paise,
            total_pnl_paise=total_pnl,
            total_fees_paise=total_fees,
            win_rate=win_rate,
            avg_r=avg_r,
            max_drawdown_paise=max_drawdown_paise,
            max_drawdown_pct=max_drawdown_pct,
            trades=trades,
            winning_trades=winning,
            losing_trades=losing,
        )

    def save(self, result: BacktestResult, path: Path) -> None:
        """Persist the backtest result as JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.tmp")
        tmp.write_text(json.dumps(result.to_dict(), indent=2), encoding="utf8")
        tmp.replace(path)


def run_backtest(
    cache: Optional[HistoricalCache] = None,
    instruments: Optional[Mapping[str, dict]] = None,
    strategy_name: str = "opening_range",
    strategy_kwargs: Optional[dict] = None,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    holdout_from: Optional[date] = None,
    save_path: Optional[Path] = None,
    **backtest_kwargs,
) -> BacktestResult:
    """Convenience: build cache, strategy and backtester, then run.

    ``holdout_from`` defaults to 2026-12-04 (the NSE holdout reserved for
    untouched evaluation) unless overridden.
    """
    if cache is None:
        cache = HistoricalCache()
    if instruments is None:
        instruments = HistoricalCache.load_nse_instruments()
    strategy = load_strategy(strategy_name, **(strategy_kwargs or {}))
    bt = Backtester(
        cache, instruments, strategy,
        holdout_from=holdout_from, **backtest_kwargs,
    )
    result = bt.run(from_date=from_date, to_date=to_date)
    if save_path is not None:
        bt.save(result, save_path)
    cache.close()
    return result


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strategy", choices=["opening_range", "momentum", "vwap"],
                        default="opening_range", help="Strategy to backtest.")
    parser.add_argument("--from-date", help="Start date YYYY-MM-DD.")
    parser.add_argument("--to-date", help="End date YYYY-MM-DD.")
    parser.add_argument("--holdout-from", help="Holdout start date YYYY-MM-DD "
                        "(excluded from backtest, reserved for evaluation).")
    parser.add_argument("--starting-equity", type=float, default=100000.0,
                        help="Starting equity in INR.")
    parser.add_argument("--slippage-bps", type=int, default=DEFAULT_SLIPPAGE_BPS,
                        help="Adverse slippage in basis points per fill.")
    parser.add_argument("--max-position", type=float, default=10000.0,
                        help="Max position size in INR.")
    parser.add_argument("--risk-per-trade", type=float, default=1000.0,
                        help="Max risk per trade in INR.")
    parser.add_argument("--max-symbols", type=int, default=None,
                        help="Limit universe size (dry-run friendly).")
    parser.add_argument("--output", type=Path, default=Path("output/backtest/backtest.json"),
                        help="Path to persist the backtest JSON.")
    args = parser.parse_args(argv)

    from_date = date.fromisoformat(args.from_date) if args.from_date else None
    to_date = date.fromisoformat(args.to_date) if args.to_date else None
    holdout_from = date.fromisoformat(args.holdout_from) if args.holdout_from else None

    cache = HistoricalCache()
    instruments = HistoricalCache.load_nse_instruments()
    if args.max_symbols is not None:
        instruments = dict(list(instruments.items())[: args.max_symbols])

    strategy_kwargs = {}
    if args.strategy == "opening_range":
        strategy_kwargs = {"opening_minutes": 15, "target_multiplier": 2.0}

    result = run_backtest(
        cache, instruments, args.strategy, strategy_kwargs,
        from_date=from_date, to_date=to_date, holdout_from=holdout_from,
        starting_equity_inr=args.starting_equity,
        slippage_bps=args.slippage_bps,
        max_position_inr=args.max_position,
        risk_per_trade_inr=args.risk_per_trade,
        save_path=args.output,
    )
    print(json.dumps(result.to_dict(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
