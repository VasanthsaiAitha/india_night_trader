"""Isolated strategy research backtests over an owned research database.

Reuses the unchanged :class:`~backend.market_data.cache.HistoricalCache` reader,
the existing :class:`~backend.backtesting.engine.Backtester` and
:func:`~backend.backtesting.comparison.compare_strategies` (ORB, Momentum,
VWAP). The holdout boundary is enforced before any strategy reads data, and only
owned research databases created by the dataset importer are accepted.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Optional

from backend.backtesting.comparison import compare_strategies
from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
from backend.market_data.cache import HistoricalCache
from backend.market_data.datasets.models import DatasetError
from backend.market_data.datasets.research_db import ResearchDatabase, utc_now_iso


def _coerce_date(value: Any) -> Optional[date]:
    if value is None or isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def run_research_backtest(
    database: Path | str,
    *,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    import_id: Optional[str] = None,
    starting_equity_inr: float = 100000.0,
    slippage_bps: int = 5,
    max_position_inr: float = 10000.0,
    risk_per_trade_inr: float = 1000.0,
    output_path: Optional[Path | str] = None,
) -> dict[str, Any]:
    """Run ORB/Momentum/VWAP on one imported dataset strictly before holdout."""
    from_date = _coerce_date(from_date)
    to_date = _coerce_date(to_date) or (DEFAULT_HOLDOUT_FROM - timedelta(days=1))
    if to_date >= DEFAULT_HOLDOUT_FROM:
        raise ValueError(
            f"to_date {to_date.isoformat()} is at or after the holdout cutoff "
            f"{DEFAULT_HOLDOUT_FROM.isoformat()}; holdout data is reserved for "
            "untouched evaluation."
        )
    if from_date is None:
        from_date = to_date - timedelta(days=180)
    if from_date >= DEFAULT_HOLDOUT_FROM:
        raise ValueError(
            f"from_date {from_date.isoformat()} is at or after the holdout cutoff "
            f"{DEFAULT_HOLDOUT_FROM.isoformat()}."
        )
    if from_date > to_date:
        raise ValueError("from_date must be <= to_date")

    with ResearchDatabase(database, create=False) as research:
        # The shared candle table holds the current values, not historical
        # snapshots of each import. Use one database per replay dataset.
        imports = research.list_imports()
        if len(imports) > 1:
            raise DatasetError("Use an isolated research database with one import for replay.")
        if import_id is None:
            row = research.query_one(
                """SELECT import_id FROM dataset_imports
                    WHERE status='completed'
                    ORDER BY completed_at DESC, import_id DESC LIMIT 1"""
            )
            if row is None:
                raise DatasetError(f"No completed dataset import in {database}")
            import_id = row["import_id"]
        import_row = research.get_import(import_id)
        if import_row is None or import_row["status"] != "completed":
            raise DatasetError(f"Import {import_id!r} is missing or not completed")
        if import_row["adjustment_basis"] != "unadjusted":
            raise DatasetError(
                "Replay requires unadjusted prices; retained adjusted data can be inspected separately."
            )
        instrument_rows = research.query_all(
            """SELECT i.symbol, i.token, i.name
                 FROM dataset_instruments i
                 JOIN dataset_symbol_provenance p
                   ON p.symbol=i.symbol AND p.token=i.token
                WHERE i.import_id=?
                ORDER BY i.symbol""",
            (import_id,),
        )
        instruments: dict[str, dict[str, str]] = {}
        symbol_names: set[str] = set()
        for row in instrument_rows:
            symbol, token = row["symbol"], row["token"]
            if token in instruments and instruments[token]["symbol"] != symbol:
                raise DatasetError(
                    f"Token {token!r} maps to multiple symbols in research database"
                )
            intraday = research.query_one(
                """SELECT 1 FROM candles
                    WHERE symbol=? AND token=?
                      AND trade_timestamp <> trade_date || 'T00:00:00+00:00'
                    LIMIT 1""",
                (symbol, token),
            )
            if intraday is None:
                continue
            instruments[token] = {
                "symbol": symbol,
                "token": token,
                "name": row["name"] or symbol,
            }
            symbol_names.add(symbol)
        if not instruments:
            raise DatasetError(
                f"Import {import_id!r} contains no intraday candles for replay"
            )
        report_rows = research.query_all(
            "SELECT symbol, report_json FROM dataset_symbol_reports WHERE import_id=?",
            (import_id,),
        )
        symbol_reports = {
            row["symbol"]: json.loads(row["report_json"]) for row in report_rows
        }
        quality_summary = dict(import_row["summary_json"] or {})
        descriptor = dict(import_row["descriptor_json"] or {})
        filters = dict(import_row["filters_json"] or {})

    cache = HistoricalCache(Path(database))
    try:
        comparison = compare_strategies(
            cache=cache,
            instruments=instruments,
            from_date=from_date,
            to_date=to_date,
            starting_equity_inr=starting_equity_inr,
            slippage_bps=slippage_bps,
            max_position_inr=max_position_inr,
            risk_per_trade_inr=risk_per_trade_inr,
            output_path=None,
        )
    finally:
        cache.close()

    result: dict[str, Any] = {
        "generated_at": utc_now_iso(),
        "database": str(Path(database).resolve()),
        "import_id": import_id,
        "holdout_from": DEFAULT_HOLDOUT_FROM.isoformat(),
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "provenance": {
            "provider_id": import_row["provider_id"],
            "dataset_id": import_row["dataset_id"],
            "source_label": import_row["source_label"],
            "adjustment_basis": import_row["adjustment_basis"],
            "filters": filters,
            "authorization_note": import_row["authorization_note"],
            "descriptor": descriptor,
        },
        "instruments": sorted(instruments.values(), key=lambda item: item["symbol"]),
        "quality": {
            "symbols": {
                symbol: symbol_reports[symbol]
                for symbol in sorted(symbol_names)
                if symbol in symbol_reports
            },
            "summary": quality_summary,
        },
        "backtest": comparison,
    }
    if output_path is not None:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(result, indent=2, sort_keys=True, default=str), encoding="utf-8"
        )
    return result
