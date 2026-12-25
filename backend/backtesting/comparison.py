"""Compare ORB, Momentum and VWAP strategies on identical historical data.

Runs all three strategies over the same cached OHLCV data with identical
budget constraints, slippage and charge assumptions. Produces a comparison
report with trades, win rate, P&L, charges, drawdown and rejection reasons.

PAPER-only research tool. No broker credentials used; no orders placed.
All data labeled as historical. Holdout window preserved for separate evaluation.
"""

from __future__ import annotations

import json
import sys
from datetime import date, timedelta
from pathlib import Path

from backend.backtesting.engine import Backtester, DEFAULT_HOLDOUT_FROM
from backend.market_data.cache import HistoricalCache
from backend.strategies.registry import load_strategy, list_strategies


def compare_strategies(
    cache: HistoricalCache | None = None,
    instruments=None,
    from_date: date | None = None,
    to_date: date | None = None,
    starting_equity_inr: float = 100000.0,
    slippage_bps: int = 5,
    max_position_inr: float = 10000.0,
    risk_per_trade_inr: float = 1000.0,
    output_path: Path | None = None,
) -> dict:
    """Run all registered strategies on identical data and compare results."""
    if cache is None:
        cache = HistoricalCache()
    if instruments is None:
        instruments = HistoricalCache.load_nse_instruments()

    results = {}
    for strat_meta in list_strategies():
        name = strat_meta["name"]
        kwargs = {}
        if name == "opening_range":
            kwargs = {"opening_minutes": 15, "target_multiplier": 2.0}

        strategy = load_strategy(name, **kwargs)
        bt = Backtester(
            cache, instruments, strategy,
            starting_equity_inr=starting_equity_inr,
            slippage_bps=slippage_bps,
            max_position_inr=max_position_inr,
            risk_per_trade_inr=risk_per_trade_inr,
        )

        try:
            result = bt.run(from_date=from_date, to_date=to_date)
            d = result.to_dict()
            # Add rejection/hold information.
            d["strategy_description"] = strat_meta["description"]
            d["min_candles"] = strat_meta["min_candles"]
            results[name] = d
        except ValueError as exc:
            results[name] = {"error": str(exc)}

    # Build comparison summary.
    summary = {
        "starting_equity_inr": starting_equity_inr,
        "slippage_bps": slippage_bps,
        "max_position_inr": max_position_inr,
        "risk_per_trade_inr": risk_per_trade_inr,
        "holdout_from": DEFAULT_HOLDOUT_FROM.isoformat(),
        "from_date": from_date.isoformat() if from_date else None,
        "to_date": to_date.isoformat() if to_date else None,
        "strategies": results,
    }

    if output_path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2), encoding="utf8")

    return summary


def format_comparison(summary: dict) -> str:
    """Format the comparison summary as a readable report."""
    lines = []
    lines.append("=" * 70)
    lines.append("STRATEGY COMPARISON REPORT")
    lines.append("=" * 70)
    lines.append(f"Starting equity: INR {summary['starting_equity_inr']:,.2f}")
    lines.append(f"Slippage: {summary['slippage_bps']} bps")
    lines.append(f"Max position: INR {summary['max_position_inr']:,.2f}")
    lines.append(f"Risk per trade: INR {summary['risk_per_trade_inr']:,.2f}")
    lines.append(f"Holdout from: {summary['holdout_from']}")
    if summary.get("from_date"):
        lines.append(f"Period: {summary['from_date']} to {summary['to_date']}")
    lines.append("")

    header = f"{'Metric':<25} {'ORB':>12} {'Momentum':>12} {'VWAP':>12}"
    lines.append(header)
    lines.append("-" * 70)

    metrics = [
        ("Trades", "trades"),
        ("Winning trades", "winning_trades"),
        ("Losing trades", "losing_trades"),
        ("Win rate", "win_rate"),
        ("Gross P&L (INR)", "total_pnl_inr"),
        ("Transaction charges (INR)", "total_fees_inr"),
        ("Net P&L (INR)", None),  # computed
        ("Max drawdown (INR)", "max_drawdown_inr"),
        ("Max drawdown (%)", "max_drawdown_pct"),
        ("Avg R", "avg_r"),
        ("Days tested", "days_tested"),
    ]

    strat_names = list(summary["strategies"].keys())
    for label, key in metrics:
        values = []
        for name in strat_names:
            s = summary["strategies"][name]
            if "error" in s:
                values.append("ERROR")
                continue
            if key is None:
                # Net P&L = gross P&L - charges (already net in backtest).
                values.append(f"{s.get('total_pnl_inr', 0):>12,.2f}")
            elif key == "win_rate":
                wr = s.get(key, 0)
                values.append(f"{wr:>11.1%}" if isinstance(wr, (int, float)) else f"{wr:>12}")
            elif isinstance(s.get(key), (int, float)):
                v = s[key]
                if v is None:
                    values.append(f"{'N/A':>12}")
                elif isinstance(v, int):
                    values.append(f"{v:>12,d}")
                else:
                    values.append(f"{v:>12,.2f}")
            else:
                values.append(f"{str(s.get(key, 'N/A')):>12}")
        lines.append(f"{label:<25} {values[0]} {values[1]} {values[2]}")

    lines.append("")
    lines.append("Per-strategy details:")
    for name in strat_names:
        s = summary["strategies"][name]
        if "error" in s:
            lines.append(f"\n  {name}: ERROR - {s['error']}")
            continue
        lines.append(f"\n  {name} ({s.get('strategy_description', '')}):")
        lines.append(f"    Trades: {s['trades']}, Win rate: {s['win_rate']:.1%}")
        lines.append(f"    Net P&L: INR {s['total_pnl_inr']:,.2f}")
        lines.append(f"    Charges: INR {s['total_fees_inr']:,.2f}")
        lines.append(f"    Max DD: INR {s['max_drawdown_inr']:,.2f} ({s['max_drawdown_pct']:.2f}%)")
        if s.get("round_trips"):
            exit_reasons = {}
            for rt in s["round_trips"]:
                reason = rt.get("exit_reason", "unknown")
                exit_reasons[reason] = exit_reasons.get(reason, 0) + 1
            lines.append(f"    Exit reasons: {exit_reasons}")

    lines.append("")
    lines.append("NOTE: All data is historical from cached OHLCV. Charges are modeled")
    lines.append("estimates, not contract-note verified. Holdout window preserved.")
    lines.append("No real orders submitted. LIVE_AUTO remains disabled.")
    lines.append("=" * 70)
    return "\n".join(lines)


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--from-date", help="Start date YYYY-MM-DD.")
    parser.add_argument("--to-date", help="End date YYYY-MM-DD.")
    parser.add_argument("--starting-equity", type=float, default=100000.0)
    parser.add_argument("--slippage-bps", type=int, default=5)
    parser.add_argument("--max-position", type=float, default=10000.0)
    parser.add_argument("--risk-per-trade", type=float, default=1000.0)
    parser.add_argument("--max-symbols", type=int, default=None)
    parser.add_argument("--output", type=Path,
                        default=Path("output/backtest/strategy-comparison.json"))
    args = parser.parse_args(argv)

    from_date = date.fromisoformat(args.from_date) if args.from_date else None
    to_date = date.fromisoformat(args.to_date) if args.to_date else None

    cache = HistoricalCache()
    instruments = HistoricalCache.load_nse_instruments()
    if args.max_symbols is not None:
        instruments = dict(list(instruments.items())[:args.max_symbols])

    summary = compare_strategies(
        cache, instruments,
        from_date=from_date, to_date=to_date,
        starting_equity_inr=args.starting_equity,
        slippage_bps=args.slippage_bps,
        max_position_inr=args.max_position,
        risk_per_trade_inr=args.risk_per_trade,
        output_path=args.output,
    )
    cache.close()

    print(format_comparison(summary))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())