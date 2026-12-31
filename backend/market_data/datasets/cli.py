"""CLI for offline historical dataset metadata, imports, reports and backtests.

Local files only. No network requests, broker contact, or order placement.
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any, Optional

from backend.market_data.datasets.backtest import run_research_backtest
from backend.market_data.datasets.catalog import phase1_summary
from backend.market_data.datasets.identity import load_symbol_map
from backend.market_data.datasets.importer import (
    build_research_report,
    export_research_report,
    import_dataset,
)
from backend.market_data.datasets.models import DatasetFilters
from backend.market_data.datasets.research_db import ResearchDatabase


def _add_provider_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--interval", choices=("minute", "daily"), default=None)
    parser.add_argument("--exchange", choices=("nse", "bse"), default=None)
    parser.add_argument("--adjustment", choices=("raw", "adjusted"), default=None)
    parser.add_argument("--adjustment-basis", default=None)
    parser.add_argument(
        "--timestamp-convention", choices=("minute_start", "minute_end"), default=None
    )


def _build_adapter_options(args: argparse.Namespace) -> dict[str, Any]:
    options: dict[str, Any] = {}
    if args.interval is not None:
        options["interval"] = args.interval
    if args.exchange is not None:
        options["exchange"] = args.exchange
    if args.adjustment is not None:
        options["adjustment"] = args.adjustment
    if args.adjustment_basis is not None:
        options["adjustment_basis"] = args.adjustment_basis
    if args.timestamp_convention is not None:
        options["timestamp_convention"] = args.timestamp_convention
    return options


def _parse_filters(args: argparse.Namespace) -> DatasetFilters:
    symbols = None
    if getattr(args, "symbols", None):
        symbols = tuple(
            item.strip() for item in args.symbols.split(",") if item.strip()
        )
    from_date = date.fromisoformat(args.from_date) if args.from_date else None
    to_date = date.fromisoformat(args.to_date) if args.to_date else None
    return DatasetFilters(symbols=symbols, from_date=from_date, to_date=to_date)


def _cmd_phase1(args: argparse.Namespace) -> int:
    payload = phase1_summary()
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(str(output))
    else:
        print(json.dumps(payload, indent=2))
    return 0


def _cmd_import(args: argparse.Namespace) -> int:
    symbol_map = load_symbol_map(args.symbol_map) if args.symbol_map else None
    result = import_dataset(
        args.source,
        args.database,
        provider=args.provider,
        authorization_note=args.authorization_note,
        symbol_map=symbol_map,
        filters=_parse_filters(args),
        apply_revisions=args.apply_revisions,
        strict_symbols=args.strict_symbols,
        adapter_options=_build_adapter_options(args),
    )
    report_path = None
    if args.report:
        export_research_report(args.database, args.report, result["import_id"])
        report_path = str(args.report)
    compact = {
        key: result[key]
        for key in (
            "import_id", "status", "database", "provider_id", "dataset_id",
            "source_label", "adjustment_basis", "bar_interval", "exchange",
            "filters", "files_discovered", "files_processed", "files_skipped",
            "stored", "holdout_from",
        )
    }
    compact["summary"] = result["summary"]
    compact["report_path"] = report_path
    compact["symbols"] = {
        symbol: {
            "actual_candles": report["actual_candles"],
            "expected_candles": report["expected_candles"],
            "missing_minutes": report["missing_minutes"],
            "replay_eligibility": report["replay_eligibility"],
            "replay_reasons": report["replay_reasons"],
        }
        for symbol, report in result["symbols"].items()
    }
    print(json.dumps(compact, indent=2, default=str))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    if args.output:
        report = export_research_report(args.database, args.output, args.import_id)
        print(json.dumps({
            "output": str(args.output),
            "import_id": report["import_id"],
            "symbols": sorted(report["symbols"]),
        }, indent=2))
        return 0
    report = build_research_report(args.database, args.import_id)
    print(json.dumps(report, indent=2, default=str))
    return 0


def _cmd_backtest(args: argparse.Namespace) -> int:
    result = run_research_backtest(
        args.database,
        from_date=date.fromisoformat(args.from_date) if args.from_date else None,
        to_date=date.fromisoformat(args.to_date) if args.to_date else None,
        import_id=args.import_id,
        starting_equity_inr=args.starting_equity,
        slippage_bps=args.slippage_bps,
        max_position_inr=args.max_position,
        risk_per_trade_inr=args.risk_per_trade,
        output_path=args.output,
    )
    summary = {
        "database": result["database"],
        "import_id": result["import_id"],
        "from_date": result["from_date"],
        "to_date": result["to_date"],
        "holdout_from": result["holdout_from"],
        "instruments": result["instruments"],
        "strategies": {
            name: {
                key: value
                for key, value in data.items()
                if key in {
                    "trades", "win_rate", "total_pnl_inr", "total_fees_inr",
                    "max_drawdown_inr", "max_drawdown_pct", "days_tested", "error",
                }
            }
            for name, data in result["backtest"]["strategies"].items()
        },
        "output": str(args.output) if args.output else None,
    }
    print(json.dumps(summary, indent=2, default=str))
    return 0


def _cmd_list_imports(args: argparse.Namespace) -> int:
    with ResearchDatabase(args.database, create=False) as research:
        print(json.dumps({"imports": research.list_imports()}, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    phase1 = sub.add_parser("phase1", help="Print metadata-only Phase 1 summary.")
    phase1.add_argument("--output", type=Path, default=None)
    phase1.set_defaults(func=_cmd_phase1)

    ingest = sub.add_parser("import", help="Import a local dataset snapshot.")
    ingest.add_argument("--source", required=True)
    ingest.add_argument("--database", required=True)
    ingest.add_argument(
        "--provider",
        default="authorized_csv",
        help="authorized_csv | bsakash137 | msx | tejhq (or catalog aliases)",
    )
    ingest.add_argument("--authorization-note", required=True)
    ingest.add_argument("--symbol-map", type=Path, default=None)
    ingest.add_argument("--symbols", default=None, help="Comma-separated canonical/source symbols")
    ingest.add_argument("--from-date", default=None)
    ingest.add_argument("--to-date", default=None)
    ingest.add_argument("--apply-revisions", action="store_true")
    ingest.add_argument("--strict-symbols", action="store_true")
    ingest.add_argument("--report", type=Path, default=None)
    _add_provider_options(ingest)
    ingest.set_defaults(func=_cmd_import)

    report = sub.add_parser("report", help="Print or export a dataset quality report.")
    report.add_argument("--database", required=True)
    report.add_argument("--import-id", default=None)
    report.add_argument("--output", type=Path, default=None)
    report.set_defaults(func=_cmd_report)

    backtest = sub.add_parser("backtest", help="Run ORB/Momentum/VWAP on a research DB.")
    backtest.add_argument("--database", required=True)
    backtest.add_argument("--import-id", default=None)
    backtest.add_argument("--from-date", default=None)
    backtest.add_argument("--to-date", default=None)
    backtest.add_argument("--starting-equity", type=float, default=100000.0)
    backtest.add_argument("--slippage-bps", type=int, default=5)
    backtest.add_argument("--max-position", type=float, default=10000.0)
    backtest.add_argument("--risk-per-trade", type=float, default=1000.0)
    backtest.add_argument("--output", type=Path, default=None)
    backtest.set_defaults(func=_cmd_backtest)

    listing = sub.add_parser("list-imports", help="List imports in a research database.")
    listing.add_argument("--database", required=True)
    listing.set_defaults(func=_cmd_list_imports)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))
