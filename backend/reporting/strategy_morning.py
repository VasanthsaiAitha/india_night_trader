"""Strategy research morning report builder and JSON/CSV/HTML renderers.

Reports are archival research snapshots of simulated PAPER evidence only.
They contain exactly 15 ordered sections, clearly mark incomplete sessions,
disclose estimated charges/slippage and provenance, never overwrite a prior
export and contain no investment recommendations or advice.

All monetary values come from integer paise records; INR display values use
``Decimal`` conversion via the analytics module. No broker or execution code is
imported here.
"""

from __future__ import annotations

import csv
import hashlib
import html
import io
import json
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Mapping, Optional, Sequence

from backend.analytics.strategy_research import compare_portfolios, compute_metrics
from backend.core.file_io import atomic_write

UTC = timezone.utc
SCHEMA_VERSION = "strategy-research-morning-report-v1"
REPORT_TITLE = "India Night Trader - Strategy Research Morning Report"

DISCLAIMER = (
    "Research and simulated PAPER reporting only. This document contains no "
    "investment advice and makes no investment recommendations. Estimated "
    "charges and modeled slippage are approximations, not contract-note figures. "
    "No broker order was submitted; LIVE_AUTO is disabled."
)

SECTION_DEFINITIONS: tuple[tuple[str, str], ...] = (
    ("report_metadata", "Report metadata and provenance"),
    ("executive_summary", "Executive summary and session outcome"),
    ("session_configuration", "Session configuration"),
    ("market_data_health", "Market data health and provenance"),
    ("selection_scan", "Universe screening and signal scan"),
    ("portfolio_configuration", "Portfolio configuration"),
    ("performance_metrics", "Portfolio performance metrics"),
    ("strategy_comparison", "Side-by-side strategy comparison"),
    ("open_positions", "Open positions by portfolio"),
    ("closed_trades", "Closed round trips and trade ledger"),
    ("simulated_fills", "Simulated order fills"),
    ("observed_signals", "Observed strategy signals"),
    ("rejection_analysis", "Rejection and blocker analysis"),
    ("equity_and_drawdown", "Equity curves and drawdown"),
    ("accounting_and_disclosures", "Estimated charges, accounting and disclosures"),
)
assert len(SECTION_DEFINITIONS) == 15


def _mapping(value) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _list(value) -> list:
    return list(value) if isinstance(value, (list, tuple)) else []


def _paise_to_inr(value) -> Optional[float]:
    if value is None:
        return None
    try:
        amount = Decimal(str(int(value))) / Decimal(100)
    except (TypeError, ValueError, ArithmeticError):
        return None
    return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, ArithmeticError):
        return default


def _json_safe(value):
    if isinstance(value, Mapping):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (datetime,)):
        return value.isoformat()
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _classify(report: Mapping, strategy: Mapping) -> str:
    data_label = report.get("data_label")
    signal_mode = strategy.get("signal_mode") or _mapping(
        _mapping(report.get("config")).get("strategy")
    ).get("signal_mode")
    if data_label == "synthetic":
        return "synthetic_paper"
    if strategy and signal_mode == "live":
        return "live_paper"
    if strategy:
        return "historical_cache_paper"
    return "historical_replay"


def normalise_portfolios(report: Mapping) -> dict[str, dict]:
    """Return independent per-portfolio research records without pooling."""
    strategy = _mapping(report.get("strategy"))
    raw_portfolios = strategy.get("portfolios")
    bundles: dict[str, Mapping] = {}
    if isinstance(raw_portfolios, Mapping):
        for name, value in raw_portfolios.items():
            if isinstance(value, Mapping):
                bundles[str(name)] = value
    elif isinstance(raw_portfolios, (list, tuple)):
        for value in raw_portfolios:
            if isinstance(value, Mapping):
                name = value.get("portfolio") or value.get("strategy")
                if name:
                    bundles[str(name)] = value

    if not bundles:
        # Legacy PAPER report or shared session aggregate fallback.
        state = _mapping(report.get("state"))
        engine = _mapping(strategy.get("engine"))
        curve = _list(report.get("curve"))
        bundles["shared"] = {
            "strategy": "shared",
            "settings": {
                "strategy": "shared",
                "evaluation_mode": "shared",
                "starting_capital_inr": _paise_to_inr(report.get("starting_cash")),
            },
            "starting_capital_paise": _int(report.get("starting_cash")),
            "cash_paise": _int(state.get("cash")),
            "realized_pnl_paise": _int(state.get("realized")),
            "fees_paid_paise": _int(state.get("fees")),
            "unrealized_pnl_paise": None,
            "equity_paise": _int(report.get("equity")),
            "status": engine,
            "performance": strategy.get("performance"),
            "open_positions": {
                str(symbol): dict(value)
                for symbol, value in _mapping(state.get("positions")).items()
                if isinstance(value, Mapping)
            },
            "closed_trades": [],
            "equity_curve": curve,
        }

    result: dict[str, dict] = {}
    for name, item in sorted(bundles.items()):
        trades = [
            dict(trade) if isinstance(trade, Mapping) else trade
            for trade in _list(item.get("closed_trades"))
        ]
        curve = [
            {
                "at": point.get("at"),
                "value": _int(point.get("value")),
                "value_paise": _int(point.get("value")),
                "equity_inr": _paise_to_inr(point.get("value")),
            }
            for point in _list(item.get("equity_curve"))
            if isinstance(point, Mapping)
        ]
        open_positions = _mapping(item.get("open_positions"))
        existing_metrics = _mapping(item.get("analytics")) or _mapping(
            item.get("performance")
        )
        starting = _int(
            item.get("starting_capital_paise"),
            _int(item.get("starting_capital")),
        )
        if trades or not existing_metrics:
            metrics = compute_metrics(
                trades,
                starting_capital_paise=starting,
                equity_curve_paise=[point["value_paise"] for point in curve],
                open_positions=len(open_positions),
                deployed_paise=item.get("deployed_paise"),
                daily_realized_paise=item.get("daily_realized_paise"),
                daily_loss_limit_paise=item.get("daily_loss_limit_paise"),
                unrealized_pnl_paise=(
                    _int(item.get("unrealized_pnl_paise"))
                    if item.get("unrealized_pnl_paise") is not None
                    else None
                ),
                fees_paid_paise=(
                    _int(item.get("fees_paid_paise"))
                    if item.get("fees_paid_paise") is not None
                    else None
                ),
                realized_pnl_paise=(
                    _int(item.get("realized_pnl_paise"))
                    if item.get("realized_pnl_paise") is not None
                    else None
                ),
            )
        else:
            metrics = dict(existing_metrics)
        result[name] = {
            "portfolio": name,
            "strategy": str(item.get("strategy") or name),
            "settings": _json_safe(_mapping(item.get("settings"))),
            "starting_capital_paise": starting,
            "cash_paise": _int(item.get("cash_paise")),
            "realized_pnl_paise": _int(item.get("realized_pnl_paise")),
            "fees_paid_paise": _int(item.get("fees_paid_paise")),
            "unrealized_pnl_paise": (
                _int(item.get("unrealized_pnl_paise"))
                if item.get("unrealized_pnl_paise") is not None
                else None
            ),
            "equity_paise": _int(item.get("equity_paise")),
            "peak_equity_paise": _int(item.get("peak_equity_paise"), starting),
            "max_drawdown_paise": _int(item.get("max_drawdown_paise")),
            "metrics": metrics,
            "engine_status": _json_safe(_mapping(item.get("status"))),
            "open_positions": _json_safe(open_positions),
            "open_positions_count": len(open_positions),
            "closed_trades": _json_safe(trades),
            "closed_trade_count": len(trades),
            "equity_curve": curve,
        }
    return result


def market_data_health_from_report(report: Mapping) -> dict:
    """Derive explicit market-data health rows from a PAPER report."""
    strategy = _mapping(report.get("strategy"))
    verification = _mapping(strategy.get("verification"))
    symbols: dict[str, dict] = {}
    market = _mapping(verification.get("market_data"))
    for symbol, item in _mapping(market.get("symbols")).items():
        if not isinstance(item, Mapping):
            continue
        symbols[str(symbol)] = {
            "symbol": str(symbol),
            "source": item.get("source") or strategy.get("data_source"),
            "observed_at": item.get("observed_at") or verification.get("evaluated_at"),
            "bar_count": _int(item.get("bar_count"), 0),
            "first_bar_at": item.get("first_bar_at"),
            "last_bar_at": item.get("last_bar_at"),
            "skipped_rows": _int(item.get("skipped_rows"), 0),
            "rejected_provider_bars": _int(item.get("rejected_provider_bars"), 0),
            "cache_written": bool(item.get("cache_written", False)),
            "holdout_touched": bool(item.get("holdout_touched", False)),
            "rejection_reason": item.get("rejection_reason"),
            "error": item.get("error"),
        }
    scan = _mapping(strategy.get("scan"))
    for candidate in _list(scan.get("candidates")):
        if not isinstance(candidate, Mapping):
            continue
        symbol = candidate.get("symbol")
        if not symbol:
            continue
        provenance = _mapping(candidate.get("provenance"))
        if str(symbol) in symbols:
            entry = symbols[str(symbol)]
            entry.setdefault("rejection_reason", candidate.get("rejection_reason"))
            continue
        symbols[str(symbol)] = {
            "symbol": str(symbol),
            "source": candidate.get("data_source") or provenance.get("source"),
            "observed_at": provenance.get("observed_at") or scan.get("as_of"),
            "bar_count": _int(candidate.get("candle_count"), 0),
            "first_bar_at": provenance.get("first_bar_at"),
            "last_bar_at": provenance.get("last_bar_at"),
            "skipped_rows": _int(provenance.get("skipped_rows"), 0),
            "rejected_provider_bars": _int(provenance.get("rejected_provider_bars"), 0),
            "cache_written": bool(provenance.get("cache_written", False)),
            "holdout_touched": bool(provenance.get("holdout_touched", False)),
            "rejection_reason": candidate.get("rejection_reason"),
            "error": provenance.get("error"),
        }
    rows = [symbols[name] for name in sorted(symbols)]
    with_bars = sum(1 for row in rows if (row.get("bar_count") or 0) > 0)
    with_errors = sum(
        1 for row in rows if row.get("error") or row.get("rejection_reason")
    )
    return {
        "status": "available" if rows else "unavailable",
        "session_id": None,
        "signal_mode": strategy.get("signal_mode"),
        "evaluation_mode": strategy.get("evaluation_mode"),
        "data_source": strategy.get("data_source"),
        "quote_source": strategy.get("quote_source"),
        "scan_error": strategy.get("scan_error"),
        "minute_sources": list(market.get("minute_sources") or []),
        "last_quote_accepted_at": market.get("last_quote_accepted_at"),
        "cache_written": any(row["cache_written"] for row in rows),
        "holdout_touched": any(row["holdout_touched"] for row in rows),
        "symbols": rows,
        "counts": {
            "symbols": len(rows),
            "with_bars": with_bars,
            "with_errors": with_errors,
            "cache_written": any(row["cache_written"] for row in rows),
            "holdout_touched": any(row["holdout_touched"] for row in rows),
        },
        "note": (
            "Observed validated market-data provenance only; missing, stale or "
            "rejected data is reported explicitly and no candles are fabricated."
            if rows
            else "No market-data provenance is available for this session."
        ),
    }


def signals_from_report(report: Mapping) -> list[dict]:
    strategy = _mapping(report.get("strategy"))
    scan = _mapping(strategy.get("scan"))
    rows: list[dict] = []
    for candidate in _list(scan.get("candidates")):
        if not isinstance(candidate, Mapping):
            continue
        symbol = str(candidate.get("symbol") or "")
        token = candidate.get("token")
        rank = candidate.get("rank")
        score = candidate.get("score")
        for signal in _list(candidate.get("signals")):
            if not isinstance(signal, Mapping):
                continue
            rows.append({
                "symbol": symbol,
                "token": str(token) if token is not None else None,
                "strategy": str(signal.get("strategy") or "unknown"),
                "side": str(signal.get("side") or "HOLD").upper(),
                "confidence": signal.get("confidence"),
                "entry_inr": signal.get("entry_inr"),
                "stop_inr": signal.get("stop_inr"),
                "target_inr": signal.get("target_inr"),
                "reason": str(signal.get("reason") or ""),
                "as_of": signal.get("as_of"),
                "observed_at": scan.get("as_of"),
                "data_source": candidate.get("data_source"),
                "selection_rank": rank,
                "selection_score": score,
            })
    return rows


def rejections_from_report(report: Mapping) -> list[dict]:
    strategy = _mapping(report.get("strategy"))
    scan = _mapping(strategy.get("scan"))
    rows: list[dict] = []
    for candidate in _list(scan.get("candidates")):
        if not isinstance(candidate, Mapping):
            continue
        symbol = candidate.get("symbol")
        if candidate.get("rejection_reason"):
            rows.append({
                "category": "signal",
                "strategy": None,
                "symbol": symbol,
                "reason": str(candidate.get("rejection_reason")),
            })
        for failure in _list(candidate.get("failures")):
            rows.append({
                "category": "signal_failure",
                "strategy": None,
                "symbol": symbol,
                "reason": str(failure),
            })
    for item in _list(scan.get("rejected_sample")):
        if isinstance(item, Mapping):
            rows.append({
                "category": "scan",
                "strategy": None,
                "symbol": item.get("symbol"),
                "reason": str(item.get("reason") or "Screened out"),
            })
    for text in _list(strategy.get("rejections")):
        message = str(text)
        symbol = None
        strategy_name = None
        reason = message
        parts = message.split(" ", 3)
        if len(parts) == 4 and parts[2] in ("BUY", "SELL", "BUY:", "SELL:"):
            symbol, strategy_name, reason = parts[0], parts[1], parts[3]
        elif len(parts) == 3 and parts[2].endswith(":"):
            symbol, strategy_name, reason = parts[0], parts[1], parts[2].rstrip(":")
        rows.append({
            "category": "execution",
            "strategy": strategy_name,
            "symbol": symbol,
            "reason": reason,
        })
    return rows


def flatten_trades(portfolios: Mapping[str, Mapping]) -> list[dict]:
    rows: list[dict] = []
    for name, bundle in sorted(portfolios.items()):
        for trade in _list(bundle.get("closed_trades")):
            if not isinstance(trade, Mapping):
                continue
            entry_fee = _int(trade.get("entry_fee_paise"))
            exit_fee = _int(trade.get("exit_fee_paise"))
            gross = _int(trade.get("gross_pnl_paise"))
            net = _int(trade.get("net_pnl_paise"), gross - entry_fee - exit_fee)
            rows.append({
                "portfolio": name,
                "strategy": str(trade.get("strategy") or name),
                "symbol": str(trade.get("symbol") or ""),
                "side": str(trade.get("side") or "BUY"),
                "quantity": _int(trade.get("quantity")),
                "entry_price_inr": _paise_to_inr(trade.get("entry_price_paise")),
                "exit_price_inr": _paise_to_inr(trade.get("exit_price_paise")),
                "entry_date": trade.get("entry_date"),
                "exit_date": trade.get("exit_date"),
                "entry_fee_inr": _paise_to_inr(entry_fee),
                "exit_fee_inr": _paise_to_inr(exit_fee),
                "fees_inr": _paise_to_inr(entry_fee + exit_fee),
                "gross_pnl_inr": _paise_to_inr(gross),
                "net_pnl_inr": _paise_to_inr(net),
                "exit_reason": str(trade.get("exit_reason") or ""),
                "signal_confidence": trade.get("signal_confidence"),
            })
    rows.sort(key=lambda row: (str(row.get("exit_date") or ""), row["portfolio"], row["symbol"]))
    return rows


def _section(
    order: int,
    section_id: str,
    title: str,
    summary: str,
    data,
    *,
    status: str = "available",
) -> dict:
    return {
        "order": order,
        "id": section_id,
        "title": title,
        "status": status,
        "summary": summary,
        "data": _json_safe(data),
    }


def build_morning_report(
    report: Mapping,
    *,
    session_id: Optional[str] = None,
    generated_at: Optional[str] = None,
    classification: Optional[str] = None,
    completion_status: Optional[str] = None,
    provenance: Optional[Mapping] = None,
    equity_history: Optional[Mapping[str, Sequence[Mapping]]] = None,
) -> dict:
    """Build the 15-section morning report snapshot from a PAPER report."""
    if not isinstance(report, Mapping):
        raise ValueError("A PAPER report mapping is required")
    stamp = generated_at or _now_iso()
    strategy = _mapping(report.get("strategy"))
    state = _mapping(report.get("state"))
    config = _mapping(report.get("config"))
    outcome = _mapping(state.get("session_outcome"))
    resolved_session = session_id or strategy.get("session_id") or "unsaved-session"
    outcome_status = str(outcome.get("status") or "unknown")
    resolved_completion = str(completion_status or outcome_status)
    if resolved_completion not in ("running", "complete", "incomplete"):
        resolved_completion = "incomplete"
    incomplete = resolved_completion != "complete"
    incomplete_reason = None
    if incomplete:
        incomplete_reason = (
            str(outcome.get("detail") or "")
            or (
                "Session is still running; this snapshot is incomplete."
                if resolved_completion == "running"
                else "Session did not reach a complete outcome."
            )
        )
    resolved_classification = classification or _classify(report, strategy)
    evaluation_mode = (
        strategy.get("evaluation_mode")
        or _mapping(config.get("strategy")).get("evaluation_mode")
        or "shared"
    )
    signal_mode = (
        strategy.get("signal_mode")
        or _mapping(config.get("strategy")).get("signal_mode")
        or "historical"
    )
    data_label = report.get("data_label")
    portfolios = normalise_portfolios(report)
    comparison = strategy.get("comparison") if isinstance(
        strategy.get("comparison"), Mapping
    ) else compare_portfolios(
        {name: {"metrics": bundle["metrics"]} for name, bundle in portfolios.items()}
    )
    market_data = market_data_health_from_report(report)
    market_data["session_id"] = resolved_session
    signals = signals_from_report(report)
    rejections = rejections_from_report(report)
    trades = flatten_trades(portfolios)

    # Per-portfolio equity points prefer persisted joins when supplied.
    supplied_curves = equity_history if isinstance(equity_history, Mapping) else {}
    equity_by_portfolio: dict[str, list[dict]] = {}
    for name, bundle in portfolios.items():
        points = [
            {
                "at": point.get("at"),
                "value": _int(point.get("value", point.get("equity_paise"))),
                "value_paise": _int(point.get("value", point.get("equity_paise"))),
                "equity_inr": _paise_to_inr(
                    point.get("value", point.get("equity_paise"))
                ),
            }
            for point in _list(supplied_curves.get(name))
            if isinstance(point, Mapping)
        ]
        if not points:
            points = bundle.get("equity_curve") or []
        equity_by_portfolio[name] = points

    fills = []
    for fill in _list(report.get("fills")):
        if not isinstance(fill, Mapping):
            continue
        fills.append({
            "portfolio": fill.get("portfolio") or fill.get("strategy") or "shared",
            "strategy": fill.get("strategy") or fill.get("portfolio") or "shared",
            "symbol": fill.get("symbol"),
            "side": fill.get("side"),
            "qty": _int(fill.get("qty")),
            "price_inr": _paise_to_inr(fill.get("price")),
            "fee_inr": _paise_to_inr(fill.get("fee")),
            "pnl_inr": _paise_to_inr(fill.get("pnl")),
            "at": fill.get("at"),
            "reason": fill.get("reason"),
            "exit_reason": fill.get("exit_reason"),
        })

    verification = _mapping(strategy.get("verification"))
    merged_provenance = {
        "paper_only": True,
        "live_auto_enabled": False,
        "real_orders_submitted": 0,
        "simulated_fills_only": True,
        "source": "strategy_research",
        "report_source": str(config.get("data_label") or data_label or "unknown"),
        "data_label": data_label,
        "evaluation_mode": evaluation_mode,
        "signal_mode": signal_mode,
        "signal_date": strategy.get("signal_date") or strategy.get("as_of"),
        "session_date": strategy.get("session_date"),
        "strategy_scan_source": strategy.get("data_source"),
        "quote_source": strategy.get("quote_source"),
        "scan_error": strategy.get("scan_error"),
        "historical_cache_written": bool(
            verification.get("historical_cache_written", False)
        ),
        "holdout_touched": bool(verification.get("holdout_touched", False)),
        "config_hash": state.get("config_hash"),
        "order_entry_points_used": [],
    }
    if isinstance(provenance, Mapping):
        for key, value in provenance.items():
            merged_provenance.setdefault(str(key), _json_safe(value))
            if key in ("report_sha256", "report_path") and value is not None:
                merged_provenance[key] = _json_safe(value)

    by_portfolio_charges = {
        name: {
            "estimated_fees_on_closed_round_trips_inr": bundle["metrics"].get("fees_inr"),
            "estimated_all_fees_paid_inr": bundle["metrics"].get("fees_paid_inr"),
            "modeled_slippage_bps": _mapping(bundle.get("settings")).get(
                "slippage_bps"
            ),
        }
        for name, bundle in portfolios.items()
    }
    estimated_charges = {
        "model": "modeled_estimate",
        "contract_note_reconciled": False,
        "note": (
            "Estimated charges use the PAPER accounting charge model once per "
            "completed round trip; modeled slippage is embedded in fill prices "
            "and is not subtracted a second time. Figures are per isolated "
            "portfolio, never pooled into a combined account."
        ),
        "by_portfolio": by_portfolio_charges,
    }

    open_positions_by_portfolio = {
        name: bundle["open_positions"] for name, bundle in portfolios.items()
    }
    open_count = sum(
        bundle["open_positions_count"] for bundle in portfolios.values()
    )
    closed_count = sum(bundle["closed_trade_count"] for bundle in portfolios.values())
    sections: list[dict] = []

    # 1. Report metadata and provenance
    sections.append(_section(
        1, "report_metadata", "Report metadata and provenance",
        f"Session {resolved_session}; generated {stamp}; classification "
        f"{resolved_classification}; completion {resolved_completion}.",
        {
            "schema_version": SCHEMA_VERSION,
            "report_title": REPORT_TITLE,
            "session_id": resolved_session,
            "generated_at": stamp,
            "classification": resolved_classification,
            "completion_status": resolved_completion,
            "is_incomplete": incomplete,
            "provenance": merged_provenance,
            "operational_health": _json_safe(strategy.get("operational_health")),
            "disclaimer": DISCLAIMER,
            "no_investment_recommendations": True,
        },
    ))

    # 2. Executive summary and session outcome
    sections.append(_section(
        2, "executive_summary", "Executive summary and session outcome",
        f"Outcome {resolved_completion}{' (incomplete)' if incomplete else ''}; "
        f"{len(portfolios)} isolated portfolio(s), {closed_count} closed round "
        f"trip(s), {open_count} open position(s).",
        {
            "outcome_status": outcome_status,
            "outcome_detail": outcome.get("detail"),
            "completion_status": resolved_completion,
            "is_incomplete": incomplete,
            "incomplete_reason": incomplete_reason,
            "evaluation_mode": evaluation_mode,
            "signal_mode": signal_mode,
            "classification": resolved_classification,
            "strategies": list(strategy.get("strategies") or []),
            "portfolio_count": len(portfolios),
            "closed_trades": closed_count,
            "open_positions": open_count,
            "comparison_status": comparison.get("comparison_status"),
            "comparison_note": comparison.get("comparison_note"),
            "evidence_levels": {
                name: bundle["metrics"].get("evidence_level")
                for name, bundle in portfolios.items()
            },
        },
        status="incomplete" if incomplete else "available",
    ))

    # 3. Session configuration
    sections.append(_section(
        3, "session_configuration", "Session configuration",
        f"Evaluation mode {evaluation_mode}; signal mode {signal_mode}; data "
        f"label {data_label}.",
        {
            "evaluation_mode": evaluation_mode,
            "signal_mode": signal_mode,
            "data_label": data_label,
            "strategies": list(strategy.get("strategies") or []),
            "config": _json_safe(config),
            "portfolio_settings": {
                name: bundle["settings"] for name, bundle in portfolios.items()
            },
        },
    ))

    # 4. Market data health and provenance
    sections.append(_section(
        4, "market_data_health", "Market data health and provenance",
        f"{market_data['counts']['symbols']} symbol provenance row(s); "
        f"{market_data['counts']['with_bars']} with observed bars; "
        f"{market_data['counts']['with_errors']} with errors; holdout touched "
        f"{'yes' if market_data['holdout_touched'] else 'no'}.",
        market_data,
        status="available" if market_data["counts"]["symbols"] else "empty",
    ))

    # 5. Universe screening and signal scan
    scan = _mapping(strategy.get("scan"))
    sections.append(_section(
        5, "selection_scan", "Universe screening and signal scan",
        (
            f"Scan as of {scan.get('as_of') or 'unavailable'}: "
            f"{scan.get('universe_size', 0)} universe / "
            f"{scan.get('screened_count', 0)} screened / "
            f"{scan.get('shortlist_size', 0)} shortlisted / "
            f"{scan.get('evaluated_count', 0)} evaluated / "
            f"{scan.get('rejected_count', 0)} rejected."
            if scan
            else (strategy.get("scan_error") or "No strategy scan recorded.")
        ),
        {
            "scan": _json_safe({
                key: scan.get(key)
                for key in (
                    "as_of", "signal_mode", "data_source", "selection_source",
                    "universe_size", "master_size", "screened_count",
                    "shortlist_size", "sampled_count", "sampled_symbols",
                    "evaluated_count", "rejected_count", "rejected_by_reason",
                    "rejected_truncated",
                )
            }),
            "scan_error": strategy.get("scan_error"),
            "selected_symbols": [
                candidate.get("symbol")
                for candidate in _list(scan.get("candidates"))
                if isinstance(candidate, Mapping)
            ],
        },
        status="available" if scan else "empty",
    ))

    # 6. Portfolio configuration
    sections.append(_section(
        6, "portfolio_configuration", "Portfolio configuration",
        f"{len(portfolios)} isolated portfolio configuration(s); virtual "
        "accounts are independent and never combined.",
        {
            "evaluation_mode": evaluation_mode,
            "independent": evaluation_mode == "independent",
            "accounting_note": strategy.get("accounting_note"),
            "portfolios": {
                name: {
                    "strategy": name,
                    "settings": bundle["settings"],
                    "starting_capital_inr": _paise_to_inr(
                        bundle["starting_capital_paise"]
                    ),
                }
                for name, bundle in portfolios.items()
            },
        },
    ))

    # 7. Portfolio performance metrics
    sections.append(_section(
        7, "performance_metrics", "Portfolio performance metrics",
        "; ".join(
            f"{name}: {bundle['metrics'].get('total_trades', 0)} trade(s), "
            f"net INR {bundle['metrics'].get('net_pnl_inr')}, "
            f"evidence {bundle['metrics'].get('evidence_level')}"
            for name, bundle in portfolios.items()
        ) or "No portfolio metrics available.",
        {
            "metrics_by_portfolio": {
                name: bundle["metrics"] for name, bundle in portfolios.items()
            },
            "formulas": {
                "fees_inr": "Entry + exit fees once per completed closed round trip.",
                "net_pnl_inr": "Gross P&L minus entry and exit fees; slippage embedded in fill prices.",
                "win_rate": "Winning / total closed round trips; unavailable when no trades.",
                "profit_factor": "Sum winning net P&L / abs(sum losing net P&L); unavailable without losses.",
                "max_drawdown": "Peak-to-trough equity drawdown; requires at least two equity observations.",
            },
            "unavailable_metrics": {
                name: bundle["metrics"].get("unavailable_metrics", {})
                for name, bundle in portfolios.items()
            },
            "portfolios_with_insufficient_evidence": [
                name for name, bundle in portfolios.items()
                if bundle["metrics"].get("insufficient_evidence")
            ],
        },
    ))

    # 8. Side-by-side strategy comparison
    sections.append(_section(
        8, "strategy_comparison", "Side-by-side strategy comparison",
        str(comparison.get("comparison_note") or comparison.get("comparison_status")),
        comparison,
        status="available" if comparison.get("comparison_status") == "available" else "insufficient_evidence",
    ))

    # 9. Open positions by portfolio
    sections.append(_section(
        9, "open_positions", "Open positions by portfolio",
        f"{open_count} open simulated position(s) across {len(portfolios)} "
        "isolated portfolio(s).",
        {
            "open_positions_by_portfolio": open_positions_by_portfolio,
            "open_positions_count": open_count,
            "note": (
                "Unrealized marks use available bids; positions without a usable "
                "quote are carried at cost basis and are never assigned a "
                "fabricated price."
            ),
        },
        status="available" if open_count else "empty",
    ))

    # 10. Closed round trips and trade ledger
    sections.append(_section(
        10, "closed_trades", "Closed round trips and trade ledger",
        f"{len(trades)} closed simulated round trip(s).",
        {
            "closed_trades": trades,
            "total_closed_trades": len(trades),
        },
        status="available" if trades else "empty",
    ))

    # 11. Simulated order fills
    sections.append(_section(
        11, "simulated_fills", "Simulated order fills",
        f"{len(fills)} simulated fill(s); no real orders submitted.",
        {
            "fills": fills,
            "total_fills": len(fills),
            "real_orders_submitted": 0,
        },
        status="available" if fills else "empty",
    ))

    # 12. Observed strategy signals
    sections.append(_section(
        12, "observed_signals", "Observed strategy signals",
        f"{len(signals)} strategy signal evaluation(s) observed.",
        {
            "signals": signals,
            "total_signals": len(signals),
            "research_only": True,
        },
        status="available" if signals else "empty",
    ))

    # 13. Rejection and blocker analysis
    by_category: dict[str, int] = {}
    by_reason: dict[str, int] = {}
    for row in rejections:
        by_category[row["category"]] = by_category.get(row["category"], 0) + 1
        by_reason[row["reason"]] = by_reason.get(row["reason"], 0) + 1
    top_reasons = sorted(by_reason.items(), key=lambda item: (-item[1], item[0]))[:20]
    sections.append(_section(
        13, "rejection_analysis", "Rejection and blocker analysis",
        f"{len(rejections)} rejection/blocker record(s) across "
        f"{len(by_category)} categor(ies).",
        {
            "total": len(rejections),
            "by_category": dict(sorted(by_category.items())),
            "by_reason": dict(sorted(by_reason.items())),
            "top_reasons": [
                {"reason": reason, "count": count}
                for reason, count in top_reasons
            ],
            "rejections": rejections,
        },
        status="available" if rejections else "empty",
    ))

    # 14. Equity curves and drawdown
    equity_rows = []
    for name, bundle in portfolios.items():
        points = equity_by_portfolio.get(name) or []
        equity_rows.append({
            "portfolio": name,
            "observations": len(points),
            "starting_capital_inr": _paise_to_inr(bundle["starting_capital_paise"]),
            "ending_equity_inr": _paise_to_inr(bundle["equity_paise"]),
            "peak_equity_paise": bundle["peak_equity_paise"],
            "max_drawdown_paise": bundle["max_drawdown_paise"],
            "max_drawdown_inr": bundle["metrics"].get("max_drawdown_inr"),
            "max_drawdown_pct": bundle["metrics"].get("max_drawdown_pct"),
            "points": points,
            "insufficient_evidence": len(points) < 2,
        })
    sections.append(_section(
        14, "equity_and_drawdown", "Equity curves and drawdown",
        f"{sum(row['observations'] for row in equity_rows)} equity "
        "observation(s) across isolated portfolios.",
        {"portfolios": equity_rows},
        status="available" if any(row["observations"] for row in equity_rows) else "empty",
    ))

    # 15. Estimated charges, accounting and disclosures
    disclosures = [
        "Simulated PAPER research only; no real broker orders were submitted.",
        "LIVE_AUTO is disabled; PAPER remains the default execution mode.",
        "Each strategy portfolio is independent when evaluation_mode is independent; virtual accounts are never pooled.",
        "Charges are modeled estimates, not contract-note verified; estimated charges are reported per portfolio once per closed round trip.",
        "Modeled adverse slippage is already embedded in simulated fill prices and is not deducted twice.",
        "No strategy is auto-promoted from research to live trading.",
        "This report contains no investment advice and no investment recommendations.",
    ]
    if incomplete:
        disclosures.append(
            f"Session completion status is {resolved_completion} (incomplete): "
            f"{incomplete_reason}"
        )
    sections.append(_section(
        15, "accounting_and_disclosures", "Estimated charges, accounting and disclosures",
        "Estimated charges, accounting policy references and mandatory disclosures.",
        {
            "estimated_charges": estimated_charges,
            "accounting": {
                "currency": "INR",
                "internal_unit": "paise",
                "decimal_accounting": True,
                "realized_pnl": "Completed closed round trips only; entry+exit fees counted once.",
                "unrealized_pnl": "Available bids with modeled exit slippage/fee; cost basis otherwise.",
                "slippage": "Embedded in simulated fill prices; not double counted.",
            },
            "provenance": merged_provenance,
            "disclosures": disclosures,
            "investment_recommendations": [],
            "no_investment_recommendations": True,
        },
    ))

    assert len(sections) == 15
    payload = {
        "schema_version": SCHEMA_VERSION,
        "report_type": "strategy_research_morning_report",
        "report_title": REPORT_TITLE,
        "session_id": resolved_session,
        "generated_at": stamp,
        "paper_only": True,
        "live_auto_enabled": False,
        "real_orders_submitted": 0,
        "classification": resolved_classification,
        "completion_status": resolved_completion,
        "outcome_status": outcome_status,
        "outcome_detail": outcome.get("detail"),
        "is_incomplete": incomplete,
        "is_complete": not incomplete,
        "incomplete_reason": incomplete_reason,
        "data_label": data_label,
        "evaluation_mode": evaluation_mode,
        "signal_mode": signal_mode,
        "session_date": strategy.get("session_date"),
        "signal_date": strategy.get("signal_date") or strategy.get("as_of"),
        "strategies": list(strategy.get("strategies") or []),
        "provenance": merged_provenance,
        "estimated_charges": estimated_charges,
        "disclosures": disclosures,
        "investment_recommendations": [],
        "no_investment_recommendations": True,
        "disclaimer": DISCLAIMER,
        "portfolios": {
            name: {
                "portfolio": name,
                "strategy": bundle["strategy"],
                "settings": bundle["settings"],
                "metrics": bundle["metrics"],
                "open_positions": bundle["open_positions"],
                "closed_trades": bundle["closed_trades"],
                "equity_curve": bundle["equity_curve"],
            }
            for name, bundle in portfolios.items()
        },
        "comparison": comparison,
        "market_data": market_data,
        "section_count": len(sections),
        "sections": sections,
    }
    return _json_safe(payload)


def render_json(payload: Mapping) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, allow_nan=False)


def _csv_text(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def render_csv(payload: Mapping) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n", quoting=csv.QUOTE_ALL)
    writer.writerow([
        "order",
        "section_id",
        "section_title",
        "status",
        "session_id",
        "classification",
        "completion_status",
        "is_incomplete",
        "data_json",
    ])
    for section in payload.get("sections") or []:
        writer.writerow([
            section.get("order"),
            _csv_text(section.get("id")),
            _csv_text(section.get("title")),
            _csv_text(section.get("status")),
            _csv_text(payload.get("session_id")),
            _csv_text(payload.get("classification")),
            _csv_text(payload.get("completion_status")),
            str(bool(payload.get("is_incomplete"))).lower(),
            json.dumps(
                section.get("data"), sort_keys=True, separators=(",", ":"),
                allow_nan=False,
            ),
        ])
    return buffer.getvalue()


def render_html(payload: Mapping) -> str:
    escape = html.escape
    banner = ""
    if payload.get("is_incomplete"):
        banner = (
            '<div class="incomplete-banner" role="alert">'
            f"<strong>INCOMPLETE SESSION ({escape(str(payload.get('completion_status')))}):</strong> "
            f"{escape(str(payload.get('incomplete_reason') or ''))}"
            "</div>"
        )
    charge_rows = []
    for name, item in sorted(
        (payload.get("estimated_charges", {}).get("by_portfolio") or {}).items()
    ):
        charge_rows.append(
            "<tr>"
            f"<td>{escape(str(name))}</td>"
            f"<td>{escape(str(item.get('estimated_fees_on_closed_round_trips_inr')))}</td>"
            f"<td>{escape(str(item.get('estimated_all_fees_paid_inr')))}</td>"
            "</tr>"
        )
    section_html = []
    for section in payload.get("sections") or []:
        data = json.dumps(
            section.get("data"), indent=2, sort_keys=True, allow_nan=False,
        )
        section_html.append(
            f'<section class="report-section" id="section-{escape(str(section.get("id")))}" '
            f'data-section="{escape(str(section.get("id")))}" data-order="{escape(str(section.get("order")))}">'
            f'<h2>{escape(str(section.get("order")))}. {escape(str(section.get("title")))}</h2>'
            f'<p>{escape(str(section.get("summary")))}</p>'
            f'<details><summary>Section data ({escape(str(section.get("status")))})</summary>'
            f"<pre>{escape(data)}</pre></details></section>"
        )
    disclosures = "".join(
        f"<li>{escape(str(line))}</li>"
        for line in payload.get("disclosures") or []
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(REPORT_TITLE)} - {escape(str(payload.get('session_id')))}</title>
<style>
body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem; color: #14213d; background: #f7f9fc; }}
h1 {{ margin-bottom: .25rem; }}
.meta, .disclosures {{ background: #fff; border: 1px solid #d8dee9; border-radius: 8px; padding: 1rem; margin: 1rem 0; }}
.incomplete-banner {{ background: #fff3cd; border: 1px solid #b7791f; color: #5f370e; padding: 1rem; border-radius: 8px; margin: 1rem 0; }}
.report-section {{ background: #fff; border: 1px solid #d8dee9; border-radius: 8px; padding: 1rem; margin: 1rem 0; }}
pre {{ white-space: pre-wrap; word-break: break-word; background: #f1f5f9; padding: .75rem; border-radius: 6px; max-height: 28rem; overflow: auto; }}
table {{ border-collapse: collapse; width: 100%; margin: .5rem 0; }}
th, td {{ border: 1px solid #d8dee9; padding: .4rem .6rem; text-align: left; }}
footer {{ margin-top: 2rem; font-size: .85rem; color: #425466; }}
</style>
</head>
<body>
<h1>{escape(REPORT_TITLE)}</h1>
{banner}
<div class="meta">
<p><strong>Session:</strong> {escape(str(payload.get('session_id')))} &middot;
<strong>Generated:</strong> {escape(str(payload.get('generated_at')))} &middot;
<strong>Classification:</strong> {escape(str(payload.get('classification')))} &middot;
<strong>Completion:</strong> {escape(str(payload.get('completion_status')))}</p>
<p><strong>Evaluation mode:</strong> {escape(str(payload.get('evaluation_mode')))} &middot;
<strong>Signal mode:</strong> {escape(str(payload.get('signal_mode')))} &middot;
<strong>PAPER only:</strong> yes &middot; <strong>Real orders:</strong> 0 &middot;
<strong>LIVE_AUTO:</strong> disabled</p>
<p><strong>Estimated charges (modeled, not contract-note verified):</strong></p>
<table><thead><tr><th>Portfolio</th><th>Fees on closed round trips (INR)</th><th>All estimated fees paid (INR)</th></tr></thead>
<tbody>{''.join(charge_rows) or '<tr><td colspan="3">No portfolio charges recorded.</td></tr>'}</tbody></table>
</div>
{''.join(section_html)}
<div class="disclosures">
<h2>Disclosures</h2>
<ul>{disclosures}</ul>
<p><strong>No investment recommendations.</strong> {escape(DISCLAIMER)}</p>
</div>
<footer>Schema {escape(SCHEMA_VERSION)} &middot; 15 sections &middot; simulated PAPER research only</footer>
</body>
</html>
"""


def write_morning_report(
    payload: Mapping,
    base_dir,
    *,
    generated_at: Optional[str] = None,
    export_id: Optional[str] = None,
) -> dict:
    """Write JSON/CSV/HTML into a new unique directory (never overwrite)."""
    if not isinstance(payload, Mapping):
        raise ValueError("Morning report payload must be a mapping")
    session_id = str(payload.get("session_id") or "unsaved-session")
    safe_session = re.sub(r"[^0-9A-Za-z._-]+", "_", session_id)[:80] or "session"
    stamp = generated_at or str(payload.get("generated_at") or _now_iso())
    safe_stamp = re.sub(r"[^0-9A-Za-z._-]+", "-", stamp)[:48] or "report"
    json_text = render_json(payload)
    csv_text = render_csv(payload)
    html_text = render_html(payload)
    digest = hashlib.sha256(json_text.encode("utf-8")).hexdigest()
    export = export_id or f"exp-{digest[:12]}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}"
    root = Path(base_dir).resolve()
    if safe_session in {".", ".."} or safe_session.endswith("."):
        safe_session = safe_session.rstrip(".") or "session"
    folder = root / safe_session / f"{safe_stamp}-{digest[:8]}"
    if not folder.resolve().is_relative_to(root):
        raise ValueError("Report directory must stay under the research export root.")
    candidate = folder
    suffix = 2
    while True:
        try:
            candidate.mkdir(parents=True, exist_ok=False)
            break
        except FileExistsError:
            candidate = folder.with_name(f"{folder.name}-{suffix}")
            suffix += 1
    json_path = candidate / "morning_report.json"
    csv_path = candidate / "morning_report.csv"
    html_path = candidate / "morning_report.html"
    atomic_write(json_path, json_text)
    atomic_write(csv_path, csv_text)
    atomic_write(html_path, html_text)
    return {
        "export_id": export,
        "session_id": session_id,
        "generated_at": stamp,
        "report_sha256": digest,
        "directory": str(candidate),
        "json_path": str(json_path),
        "csv_path": str(csv_path),
        "html_path": str(html_path),
        "sections": len(payload.get("sections") or []),
        "formats": "json,csv,html",
    }
