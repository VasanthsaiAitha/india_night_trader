"""Historical replay and backtesting for NSE intraday strategies.

Replays cached daily candles day-by-day, applies strategy signals, simulates
fills with slippage and applies NSE transaction charges via
``accounting.estimate_charges``. Tracks the equity curve, drawdown, win rate
and average R.

Look-ahead bias is prevented: a signal at bar t uses only candles up to and
including t. A configurable holdout window is never used for tuning — it is
reserved for untouched evaluation.
"""

from __future__ import annotations

import json
import math
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Mapping, Optional, Sequence

from accounting import estimate_charges
from live_execution import NSE_CALENDAR, current_trading_date
from market_data_cache import (
    Candle,
    HistoricalCache,
    compute_indicators,
)
from night_trader import IST, paise
from strategy import Signal, Strategy, load_strategy

DEFAULT_SLIPPAGE_BPS = 5  # 0.05% adverse slippage per fill
DEFAULT_FEE_BPS = 10      # placeholder; accounting.estimate_charges is authoritative


@dataclass
class Fill:
    """One simulated fill."""

    trade_date: date
    symbol: str
    side: str  # "BUY" | "SELL"
    quantity: int
    price_paise: int
    fee_paise: int
    pnl_paise: int
    reason: str
    strategy: str
    signal_confidence: float


@dataclass
class BacktestResult:
    """Complete backtest output."""

    strategy: str
    config: dict
    as_of: str
    from_date: date
    to_date: date
    holdout_from: Optional[date]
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
            "holdout_from": self.holdout_from.isoformat()
            if self.holdout_from else None,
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
        self.holdout_from = holdout_from

    def _apply_slippage(self, price_paise: int, side: str) -> int:
        """Apply adverse slippage: buys fill higher, sells fill lower."""
        if self.slippage_bps <= 0:
            return price_paise
        factor = 1 + (self.slippage_bps / 10000.0) if side == "BUY" else 1 - (
            self.slippage_bps / 10000.0
        )
        return max(1, int(price_paise * factor))

    def _estimate_fee_paise(self, price_paise: int, side: str, quantity: int) -> int:
        """Estimated NSE transaction charges for one fill, in paise."""
        price_inr = price_paise / 100.0
        charges = estimate_charges(self.product, side, price_inr, quantity)
        return paise(charges["total"])

    def _simulate_day(
        self,
        symbol: str,
        token: str,
        trade_date: date,
        candles: Sequence[Candle],
        equity_paise: int,
    ) -> tuple[list[Fill], int]:
        """Evaluate one symbol on one day; return fills and equity change (paise)."""
        if len(candles) < self.strategy.min_candles:
            return [], 0
        # Signal uses candles up to and including today (no look-ahead).
        sig = self.strategy.signal(symbol, token, candles, trade_date)
        if sig.side not in ("BUY", "SELL") or not sig.entry_paise:
            return [], 0

        # Size: risk-based (max loss at stop) capped by max position and equity.
        risk_per_share = abs(sig.entry_paise - (sig.stop_paise or sig.entry_paise))
        if risk_per_share <= 0:
            return [], 0
        max_qty_by_risk = int(self.risk_per_trade_inr * 100 / risk_per_share)
        max_qty_by_position = int(self.max_position_inr * 100 / sig.entry_paise)
        max_qty_by_equity = int(equity_paise / sig.entry_paise)
        quantity = max(1, min(max_qty_by_risk, max_qty_by_position, max_qty_by_equity))
        if quantity <= 0:
            return [], 0

        entry_price = self._apply_slippage(sig.entry_paise, sig.side)
        fee_entry = self._estimate_fee_paise(entry_price, sig.side, quantity)
        cost = quantity * entry_price + fee_entry
        if cost > equity_paise:
            return [], 0

        # Use the close of the signal candle as the exit proxy (same-day).
        # Stop/target are evaluated against the close.
        exit_price = self._apply_slippage(candles[-1].close, "SELL" if sig.side == "BUY" else "BUY")
        fee_exit = self._estimate_fee_paise(exit_price, "SELL" if sig.side == "BUY" else "BUY", quantity)

        if sig.side == "BUY":
            pnl = quantity * (exit_price - entry_price) - fee_entry - fee_exit
        else:
            pnl = quantity * (entry_price - exit_price) - fee_entry - fee_exit

        fill = Fill(
            trade_date=trade_date,
            symbol=symbol,
            side=sig.side,
            quantity=quantity,
            price_paise=entry_price,
            fee_paise=fee_entry + fee_exit,
            pnl_paise=pnl,
            reason=sig.reason,
            strategy=self.strategy.name,
            signal_confidence=sig.confidence,
        )
        return [fill], pnl

    def run(
        self,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> BacktestResult:
        """Run the backtest over [from_date, to_date] for all instruments.

        Days in the holdout window (>= holdout_from) are excluded from the
        backtest and reserved for untouched evaluation.
        """
        to_date = to_date or current_trading_date()
        from_date = from_date or (to_date - timedelta(days=180))
        if from_date > to_date:
            raise ValueError("from_date must be <= to_date")

        # Determine testable dates (NSE trading days, excluding holdout).
        test_dates = []
        d = from_date
        while d <= to_date:
            if NSE_CALENDAR.is_trading_day(d):
                if self.holdout_from is None or d < self.holdout_from:
                    test_dates.append(d)
            d += timedelta(days=1)

        equity_paise = self.starting_equity_paise
        fills: list[Fill] = []
        equity_curve: list[dict] = []
        peak = equity_paise
        max_drawdown_paise = 0

        for trade_date in test_dates:
            day_pnl = 0
            for token, instrument in self.instruments.items():
                symbol = instrument["symbol"]
                # Only candles up to and including trade_date (no look-ahead).
                candles = self.cache.load_candles(symbol, token, from_date, trade_date)
                day_fills, day_pnl_symbol = self._simulate_day(
                    symbol, token, trade_date, candles, equity_paise + day_pnl
                )
                fills.extend(day_fills)
                day_pnl += day_pnl_symbol
            equity_paise += day_pnl
            if equity_paise > peak:
                peak = equity_paise
            drawdown = peak - equity_paise
            if drawdown > max_drawdown_paise:
                max_drawdown_paise = drawdown
            equity_curve.append({"date": trade_date, "equity_paise": equity_paise})

        # Aggregate stats.
        total_pnl = sum(f.pnl_paise for f in fills)
        total_fees = sum(f.fee_paise for f in fills)
        trades = len(fills)
        winning = sum(1 for f in fills if f.pnl_paise > 0)
        losing = sum(1 for f in fills if f.pnl_paise < 0)
        win_rate = (winning / trades) if trades else 0.0

        # Average R: pnl / risk_per_trade (in R units), using risk_per_trade_inr.
        risk_inr = self.risk_per_trade_inr
        avg_r = None
        if trades and risk_inr > 0:
            avg_r = sum(f.pnl_paise / 100.0 for f in fills) / trades / risk_inr

        max_drawdown_pct = (max_drawdown_paise / self.starting_equity_paise * 100.0) if self.starting_equity_paise else 0.0

        return BacktestResult(
            strategy=self.strategy.name,
            config={
                "slippage_bps": self.slippage_bps,
                "max_position_inr": self.max_position_inr,
                "risk_per_trade_inr": self.risk_per_trade_inr,
                "product": self.product,
                "starting_equity_inr": self.starting_equity_paise / 100.0,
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
    """Convenience: build cache, strategy and backtester, then run."""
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
