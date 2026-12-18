"""Historical replay and backtesting for NSE intraday strategies.

Replays cached candles day-by-day, applies strategy signals, simulates fills
with slippage and applies NSE transaction charges via
``accounting.estimate_charges``. Tracks the equity curve, drawdown, win rate
and average R.

Execution model (realistic, causal)
-----------------------------------
* A signal fired on bar t uses only candles up to and including t (no
  look-ahead). Entry is at bar t's close plus adverse slippage.
* The position is held and resolved on subsequent bars. For each subsequent
  day's OHLC, the stop is checked before the target (conservative: a bar that
  touches both counts as the stop). If the session's open gaps past the stop,
  the fill is at the gap price (worse than the stop), modelling slippage on
  gap openings.
* If neither stop nor target is hit by the end of the backtest window, the
  position is marked-to-market at the final available close (flat at session
  close).
* Positions are rejected when the computed quantity is zero (no minimum share
  is forced).

Look-ahead bias is prevented: all decisions use only data available at or
before the decision bar. A configurable holdout window (default 2026-12-04) is
excluded from backtesting and reserved for untouched evaluation.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Mapping, Optional, Sequence

from accounting import estimate_charges
from live_execution import NSE_CALENDAR, current_trading_date
from market_data_cache import (
    Candle,
    HistoricalCache,
    paise,
)
from night_trader import IST
from strategy import Signal, Strategy, load_strategy

# Side mapping for the NSE charge estimator, which accepts "B"/"S" (not "BUY"/"SELL").
SIDE_TO_CHARGE = {"BUY": "B", "SELL": "S"}

DEFAULT_SLIPPAGE_BPS = 5  # 0.05% adverse slippage per fill
DEFAULT_HOLDOUT_FROM = date(2026, 12, 4)  # NSE holdout: reserved for evaluation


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
    exit_reason: Optional[str] = None  # "entry" | "stop" | "target" | "session_close"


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
    equity_curve: list[dict]  # {date, equity_paise}
    starting_equity_paise: int
    ending_equity_paise: int
    total_pnl_paise: int
    total_fees_paise: int
    win_rate: float
    avg_r: Optional[float]
    max_drawdown_paise: int
    max_drawdown_pct: float
    trades: int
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
            "equity_curve": [
                {"date": p["date"].isoformat() if hasattr(p["date"], "isoformat")
                 else str(p["date"]), "equity_inr": round(p["equity_paise"] / 100.0, 2)}
                for p in self.equity_curve
            ],
        }


@dataclass
class _OpenPosition:
    """An in-flight backtest position awaiting stop/target/session-close exit."""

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
        # Default holdout reserved for untouched evaluation.
        self.holdout_from = holdout_from or DEFAULT_HOLDOUT_FROM

    def _apply_slippage(self, price_paise: int, side: str) -> int:
        """Apply adverse slippage: buys fill higher, sells fill lower."""
        if self.slippage_bps <= 0:
            return price_paise
        factor = 1 + (self.slippage_bps / 10000.0) if side == "BUY" else 1 - (
            self.slippage_bps / 10000.0
        )
        return max(1, int(price_paise * factor))

    def _estimate_fee_paise(self, price_paise: int, side: str, quantity: int) -> int:
        """Estimated NSE transaction charges for one fill, in paise.

        The charge estimator accepts "B"/"S", so the signal side is mapped.
        """
        price_inr = price_paise / 100.0
        charge_side = SIDE_TO_CHARGE.get(side, side)
        charges = estimate_charges(self.product, charge_side, price_inr, quantity)
        return paise(charges["total"])

    def _size_position(self, entry_paise: int, stop_paise: Optional[int],
                       equity_paise: int) -> Optional[int]:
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
        max_qty_by_equity = int(equity_paise / entry_paise)
        quantity = min(max_qty_by_risk, max_qty_by_position, max_qty_by_equity)
        if quantity <= 0:
            return None
        return quantity

    def _resolve_exit(self, position: _OpenPosition, bar: Candle) -> Optional[tuple[int, int, str]]:
        """Evaluate stop/target on one subsequent bar.

        Returns (exit_price_paise, fee_exit_paise, exit_reason) or None if the
        position survives the bar. Stop is checked before the target; a gap
        through the stop fills at the gap price.
        """
        charge_side = "S" if position.side == "BUY" else "B"
        if position.side == "BUY":
            # Gap down through stop: fill at open (worse than stop).
            if bar.low <= position.stop_paise:
                exit_price = min(bar.open, position.stop_paise)
                exit_price = max(1, exit_price)
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "stop"
            if bar.high >= position.target_paise:
                exit_price = position.target_paise
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "target"
        else:  # SELL
            if bar.high >= position.stop_paise:
                exit_price = max(bar.open, position.stop_paise)
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "stop"
            if bar.low <= position.target_paise:
                exit_price = position.target_paise
                fee = self._estimate_fee_paise(exit_price, charge_side, position.quantity)
                return exit_price, fee, "target"
        return None

    def run(
        self,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> BacktestResult:
        """Run the backtest over [from_date, to_date] for all instruments.

        Days in the holdout window (>= holdout_from) are excluded from
        backtesting and reserved for untouched evaluation.
        """
        to_date = to_date or current_trading_date()
        from_date = from_date or (to_date - timedelta(days=180))
        if from_date > to_date:
            raise ValueError("from_date must be <= to_date")

        # Deterministic, ordered list of all candles per symbol up to to_date.
        # This lets us resolve stop/target on subsequent bars without look-ahead.
        candles_by_symbol: dict[str, list[Candle]] = {}
        for token, instrument in self.instruments.items():
            symbol = instrument["symbol"]
            candles = self.cache.load_candles_daily(symbol, token, from_date, to_date)
            candles_by_symbol[symbol] = candles

        # All testable dates (NSE trading days, excluding holdout), sorted.
        test_dates = []
        d = from_date
        while d <= to_date:
            if NSE_CALENDAR.is_trading_day(d) and d < self.holdout_from:
                test_dates.append(d)
            d += timedelta(days=1)

        equity_paise = self.starting_equity_paise
        fills: list[Fill] = []
        equity_curve: list[dict] = []
        open_positions: dict[str, _OpenPosition] = {}  # symbol -> position
        peak = equity_paise
        max_drawdown_paise = 0

        for trade_date in test_dates:
            day_pnl = 0
            # Resolve exits for open positions on today's bar first (stop/target
            # evaluated before considering new entries today).
            for symbol in list(open_positions):
                position = open_positions[symbol]
                bars = candles_by_symbol.get(symbol, [])
                # Today's bar for this symbol.
                bar = next((b for b in bars if b.trade_date == trade_date), None)
                if bar is None:
                    continue
                resolved = self._resolve_exit(position, bar)
                if resolved is not None:
                    exit_price, fee_exit, exit_reason = resolved
                    exit_side = "SELL" if position.side == "BUY" else "BUY"
                    if position.side == "BUY":
                        pnl = position.quantity * (exit_price - position.entry_price_paise) \
                            - position.fee_entry_paise - fee_exit
                    else:
                        pnl = position.quantity * (position.entry_price_paise - exit_price) \
                            - position.fee_entry_paise - fee_exit
                    fills.append(Fill(
                        trade_date=trade_date,
                        symbol=symbol,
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
                    day_pnl += pnl
                    del open_positions[symbol]

            # New entries: one position per symbol per day (no pyramiding).
            for token, instrument in self.instruments.items():
                symbol = instrument["symbol"]
                if symbol in open_positions:
                    continue
                bars = candles_by_symbol.get(symbol, [])
                # Candles up to and including today (no look-ahead).
                todays_candles = [b for b in bars if b.trade_date <= trade_date]
                if len(todays_candles) < self.strategy.min_candles:
                    continue
                sig: Signal = self.strategy.signal(symbol, token, todays_candles, trade_date)
                if sig.side not in ("BUY", "SELL") or not sig.entry_paise or not sig.stop_paise:
                    continue
                quantity = self._size_position(sig.entry_paise, sig.stop_paise,
                                               equity_paise + day_pnl)
                if quantity is None:
                    continue
                entry_price = self._apply_slippage(sig.entry_paise, sig.side)
                fee_entry = self._estimate_fee_paise(entry_price, sig.side, quantity)
                cost = quantity * entry_price + fee_entry
                if cost > equity_paise + day_pnl:
                    continue
                # Entry leg: record the buy/sell at entry price; P&L is realized
                # on the exit leg.
                fills.append(Fill(
                    trade_date=trade_date,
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
                ))
                open_positions[symbol] = _OpenPosition(
                    symbol=symbol, token=token, side=sig.side, quantity=quantity,
                    entry_price_paise=entry_price, entry_date=trade_date,
                    stop_paise=sig.stop_paise, target_paise=sig.target_paise,
                    fee_entry_paise=fee_entry, risk_per_share_paise=abs(
                        sig.entry_paise - sig.stop_paise),
                    strategy=self.strategy.name, signal_confidence=sig.confidence,
                    signal_reason=sig.reason,
                )

            equity_paise += day_pnl
            if equity_paise > peak:
                peak = equity_paise
            drawdown = peak - equity_paise
            if drawdown > max_drawdown_paise:
                max_drawdown_paise = drawdown
            equity_curve.append({"date": trade_date, "equity_paise": equity_paise})

        # Mark-to-market any still-open positions at the final available close
        # (flat at session close; not a real exit but needed to close the curve).
        last_date = test_dates[-1] if test_dates else from_date
        for symbol, position in list(open_positions.items()):
            bars = candles_by_symbol.get(symbol, [])
            bar = next((b for b in reversed(bars) if b.trade_date <= last_date), None)
            if bar is None:
                continue
            exit_price = bar.close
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
                trade_date=last_date,
                symbol=symbol,
                side=exit_side,
                quantity=position.quantity,
                price_paise=exit_price,
                fee_paise=fee_exit,
                pnl_paise=pnl,
                reason=position.signal_reason,
                strategy=position.strategy,
                signal_confidence=position.signal_confidence,
                exit_reason="session_close",
            ))

        # Aggregate stats.
        total_pnl = sum(f.pnl_paise for f in fills)
        total_fees = sum(f.fee_paise for f in fills)
        trades = len(fills)
        winning = sum(1 for f in fills if f.pnl_paise > 0)
        losing = sum(1 for f in fills if f.pnl_paise < 0)
        win_rate = (winning / trades) if trades else 0.0

        risk_inr = self.risk_per_trade_inr
        avg_r = None
        if trades and risk_inr > 0:
            avg_r = sum(f.pnl_paise / 100.0 for f in fills) / trades / risk_inr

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
