"""Strategy research performance analytics with explicit Decimal accounting.

All monetary arithmetic uses :class:`decimal.Decimal` over integer paise.
Closed round trips are the unit of realized performance: fees are summed from
each trade's entry and exit fees exactly once and net P&L is gross P&L minus
those fees. Slippage is already embedded in fill prices by the PAPER engine and
is never subtracted a second time here.

Metrics that cannot be computed from the available evidence (zero closed
trades, no losing trades, a curve shorter than two observations, zero starting
capital) are returned as ``None`` with an explicit reason under
``unavailable_metrics``; the code never invents a zero or fabricates evidence.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from typing import Mapping, Optional, Sequence

ZERO = Decimal("0")
HUNDRED = Decimal("100")


def _decimal(value) -> Decimal:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"Expected a finite decimal amount, got {value!r}")
        return value
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f"Expected a finite decimal amount, got {value!r}") from exc
    if not amount.is_finite():
        raise ValueError(f"Expected a finite decimal amount, got {value!r}")
    return amount


def _inr(paise) -> Decimal:
    """Convert integer paise into an INR Decimal quantized to 2 places."""
    return (_decimal(paise) / HUNDRED).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _inr_float(paise) -> float:
    return float(_inr(paise))


def _ratio(value: Decimal, places: str = "0.0001") -> float:
    return float(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def _field(source, name: str, default=None):
    if isinstance(source, Mapping):
        return source.get(name, default)
    return getattr(source, name, default)


def normalize_trades(trades: Sequence[object]) -> list[dict]:
    """Normalize ClosedPaperTrade objects or trade dicts to exact paise rows."""
    rows: list[dict] = []
    for trade in trades:
        entry_fee = int(_field(trade, "entry_fee_paise", 0) or 0)
        exit_fee = int(_field(trade, "exit_fee_paise", 0) or 0)
        gross = int(_field(trade, "gross_pnl_paise", 0) or 0)
        net = gross - entry_fee - exit_fee
        rows.append({
            "symbol": str(_field(trade, "symbol", "") or ""),
            "token": str(_field(trade, "token", "") or ""),
            "strategy": str(_field(trade, "strategy", "") or ""),
            "side": str(_field(trade, "side", "BUY") or "BUY"),
            "quantity": int(_field(trade, "quantity", 0) or 0),
            "entry_price_paise": int(_field(trade, "entry_price_paise", 0) or 0),
            "exit_price_paise": int(_field(trade, "exit_price_paise", 0) or 0),
            "entry_date": str(_field(trade, "entry_date", "") or ""),
            "exit_date": str(_field(trade, "exit_date", "") or ""),
            "entry_at": _field(trade, "entry_at"),
            "exit_at": _field(trade, "exit_at"),
            "planned_risk_paise": _field(trade, "planned_risk_paise"),
            "entry_fee_paise": entry_fee,
            "exit_fee_paise": exit_fee,
            "total_fees_paise": entry_fee + exit_fee,
            "gross_pnl_paise": gross,
            "net_pnl_paise": net,
            "exit_reason": str(_field(trade, "exit_reason", "") or ""),
            "signal_confidence": float(_field(trade, "signal_confidence", 0.0) or 0.0),
        })
    return rows


def _timestamp(value):
    try:
        stamp = value if isinstance(value, datetime) else datetime.fromisoformat(value)
        return stamp if stamp.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def _closed_trade_evidence(rows, unavailable):
    holding_times, outcomes, multiples = [], [], []
    for row in rows:
        entry, exit_at = _timestamp(row["entry_at"]), _timestamp(row["exit_at"])
        if exit_at is not None:
            # Simultaneous closes have a stable order across report and journal reads.
            outcomes.append((exit_at, row["symbol"], row["token"], row["net_pnl_paise"]))
        if entry is not None and exit_at is not None and exit_at >= entry:
            holding_times.append(Decimal(str((exit_at - entry).total_seconds())))
        risk = row["planned_risk_paise"]
        if type(risk) is int and risk > 0:
            multiples.append(Decimal(row["net_pnl_paise"]) / risk)

    best_wins = best_losses = None
    if rows and len(outcomes) == len(rows):
        wins = losses = best_wins = best_losses = 0
        for _, _, _, net in sorted(outcomes):
            wins = wins + 1 if net > 0 else 0
            losses = losses + 1 if net < 0 else 0
            best_wins = max(best_wins, wins)
            best_losses = max(best_losses, losses)
    else:
        unavailable["max_consecutive_wins"] = "Chronological close timestamps are required for every trade."
        unavailable["max_consecutive_losses"] = unavailable["max_consecutive_wins"]

    def average(values, key, reason):
        if rows and len(values) == len(rows):
            return _ratio(sum(values, ZERO) / len(values), "0.01" if key == "average_holding_seconds" else "0.0001")
        unavailable[key] = reason
        return None

    return {
        "max_consecutive_wins": best_wins,
        "max_consecutive_losses": best_losses,
        "average_holding_seconds": average(
            holding_times, "average_holding_seconds", "Valid entry and exit timestamps are required for every trade."
        ),
        "average_realized_r": average(
            multiples, "average_realized_r", "Positive recorded planned risk is required for every trade."
        ),
    }


def compute_metrics(
    trades: Sequence[object],
    *,
    starting_capital_paise: int,
    equity_curve_paise: Sequence[int] = (),
    open_positions: int = 0,
    unrealized_pnl_paise: Optional[int] = None,
    fees_paid_paise: Optional[int] = None,
    realized_pnl_paise: Optional[int] = None,
    deployed_paise: Optional[int] = None,
    daily_realized_paise: Optional[int] = None,
    daily_loss_limit_paise: Optional[int] = None,
) -> dict:
    """Compute Decimal performance metrics for one isolated portfolio.

    ``fees_inr`` and ``net_pnl_inr`` count completed round trips only (entry
    plus exit fees once per trade). ``fees_paid_inr`` reports all modeled fees
    paid by the book when supplied, including entry fees on still-open trades.
    """
    rows = normalize_trades(trades)
    total = len(rows)
    unavailable: dict[str, str] = {}
    starting = _decimal(starting_capital_paise)

    gross_paise = sum((Decimal(row["gross_pnl_paise"]) for row in rows), ZERO)
    fees_paise = sum((Decimal(row["total_fees_paise"]) for row in rows), ZERO)
    net_paise = sum((Decimal(row["net_pnl_paise"]) for row in rows), ZERO)
    wins = [Decimal(row["net_pnl_paise"]) for row in rows if row["net_pnl_paise"] > 0]
    losses = [Decimal(row["net_pnl_paise"]) for row in rows if row["net_pnl_paise"] < 0]
    breakeven = total - len(wins) - len(losses)

    win_rate: Optional[float]
    if total == 0:
        win_rate = None
        unavailable["win_rate"] = "No closed trades."
        unavailable["average_win_inr"] = "No winning closed trades."
        unavailable["average_loss_inr"] = "No losing closed trades."
        unavailable["profit_factor"] = "No closed trades."
        unavailable["expectancy_inr"] = "No closed trades."
        unavailable["return_pct"] = "No closed trades."
    else:
        win_rate = _ratio(Decimal(len(wins)) / Decimal(total))
        if not wins:
            unavailable["average_win_inr"] = "No winning closed trades."
        if not losses:
            unavailable["average_loss_inr"] = "No losing closed trades."

    average_win = (
        (sum(wins, ZERO) / len(wins)) if wins else None
    )
    average_loss = (
        (sum(losses, ZERO) / len(losses)) if losses else None
    )
    profit_factor: Optional[float]
    if total == 0:
        profit_factor = None
    elif not losses:
        profit_factor = None
        unavailable.setdefault(
            "profit_factor", "No losing closed trades; profit factor is undefined."
        )
    else:
        gross_wins = sum(wins, ZERO)
        gross_losses = abs(sum(losses, ZERO))
        if gross_losses == 0:
            profit_factor = None
            unavailable.setdefault("profit_factor", "Losing trades total zero.")
        else:
            profit_factor = _ratio(gross_wins / gross_losses)

    expectancy = (net_paise / Decimal(total)) if total else None
    return_pct: Optional[float]
    if total == 0:
        return_pct = None
    elif starting <= 0:
        return_pct = None
        unavailable["return_pct"] = "Starting capital must be positive."
    else:
        return_pct = _ratio((net_paise / starting) * HUNDRED, "0.01")

    exit_reasons: dict[str, int] = {}
    for row in rows:
        reason = row["exit_reason"] or "unknown"
        exit_reasons[reason] = exit_reasons.get(reason, 0) + 1

    curve = [int(value) for value in (equity_curve_paise or [])]
    max_drawdown_inr: Optional[float]
    max_drawdown_pct: Optional[float]
    if len(curve) < 2:
        max_drawdown_inr = None
        max_drawdown_pct = None
        unavailable["max_drawdown_inr"] = (
            "Equity history requires at least two observations."
        )
        unavailable["max_drawdown_pct"] = (
            "Equity history requires at least two observations."
        )
    else:
        peak = max(curve[0], int(starting)) if starting > 0 else curve[0]
        peak_dec = Decimal(peak)
        worst = ZERO
        worst_pct: Optional[Decimal] = None
        for value in curve:
            current = Decimal(value)
            if current > peak_dec:
                peak_dec = current
            drawdown = peak_dec - current
            if drawdown > worst:
                worst = drawdown
            if peak_dec > ZERO:
                percent = (drawdown / peak_dec) * HUNDRED
                if worst_pct is None or percent > worst_pct:
                    worst_pct = percent
        max_drawdown_inr = _inr_float(worst)
        if worst_pct is None:
            max_drawdown_pct = None
            unavailable["max_drawdown_pct"] = "Peak equity is not positive."
        else:
            max_drawdown_pct = _ratio(worst_pct, "0.01")

    trade_evidence = _closed_trade_evidence(rows, unavailable)
    capital_utilization = daily_loss_utilization = None
    if deployed_paise is not None and starting > ZERO:
        capital_utilization = _ratio(Decimal(deployed_paise) * HUNDRED / starting, "0.01")
    else:
        unavailable["capital_utilization_pct"] = "Allocated capital and deployed cost are required."
    if daily_realized_paise is not None and daily_loss_limit_paise is not None and daily_loss_limit_paise > 0:
        daily_loss_utilization = _ratio(
            Decimal(max(0, -daily_realized_paise)) * HUNDRED / daily_loss_limit_paise, "0.01"
        )
    else:
        unavailable["daily_loss_limit_utilization_pct"] = "Same-day realized P&L and a positive daily loss limit are required."

    insufficient = total == 0
    if insufficient:
        evidence_level = "none"
    elif len(curve) < 2:
        evidence_level = "limited"
    else:
        evidence_level = "sufficient"

    return {
        **trade_evidence,
        "capital_utilization_pct": capital_utilization,
        "daily_loss_limit_utilization_pct": daily_loss_utilization,
        "total_trades": total,
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "breakeven_trades": breakeven,
        "win_rate": win_rate,
        "gross_pnl_inr": _inr_float(gross_paise),
        "fees_inr": _inr_float(fees_paise),
        "net_pnl_inr": _inr_float(net_paise),
        "gross_pnl_paise": int(gross_paise),
        "fees_paise": int(fees_paise),
        "net_pnl_paise": int(net_paise),
        "average_win_inr": _inr_float(average_win) if average_win is not None else None,
        "average_loss_inr": _inr_float(average_loss) if average_loss is not None else None,
        "profit_factor": profit_factor,
        "expectancy_inr": _inr_float(expectancy) if expectancy is not None else None,
        "return_pct": return_pct,
        "max_drawdown_inr": max_drawdown_inr,
        "max_drawdown_pct": max_drawdown_pct,
        "exit_reasons": dict(sorted(exit_reasons.items())),
        "open_positions": int(open_positions),
        "starting_capital_inr": _inr_float(starting),
        "fees_paid_inr": (
            _inr_float(int(fees_paid_paise))
            if fees_paid_paise is not None else _inr_float(fees_paise)
        ),
        "realized_pnl_inr": (
            _inr_float(int(realized_pnl_paise))
            if realized_pnl_paise is not None else _inr_float(net_paise)
        ),
        "unrealized_pnl_inr": (
            _inr_float(int(unrealized_pnl_paise))
            if unrealized_pnl_paise is not None else None
        ),
        "insufficient_evidence": insufficient,
        "evidence_level": evidence_level,
        "unavailable_metrics": dict(sorted(unavailable.items())),
        "formulas": {
            "fees_inr": "Sum of entry+exit modeled fees over completed round trips (once per trade).",
            "net_pnl_inr": "Sum of (exit_price - entry_price) * qty - entry_fee - exit_fee; "
                           "slippage is already embedded in fill prices.",
            "win_rate": "winning_trades / total_trades (closed round trips only).",
            "profit_factor": "sum(winning net P&L) / abs(sum(losing net P&L)); "
                             "None when no losing trades exist.",
            "expectancy_inr": "net_pnl / total_trades.",
            "return_pct": "net_pnl / starting_capital * 100.",
            "average_holding_seconds": "Mean elapsed seconds from entry to exit.",
            "average_realized_r": "Mean net P&L divided by recorded planned risk for each trade.",
            "capital_utilization_pct": "Current open cost basis including entry fees / starting capital * 100.",
            "daily_loss_limit_utilization_pct": "max(0, -daily realized P&L) / configured daily loss limit * 100.",
            "max_drawdown": "max(peak equity - current equity) across observed equity points; "
                            "percentage uses the running peak at each observation; "
                            "requires at least two observations.",
        },
        "accounting": "decimal_paise",
    }


def compare_portfolios(
    portfolios: Mapping[str, Mapping[str, object]],
    *,
    min_trades_for_evidence: int = 1,
) -> dict:
    """Side-by-side comparison without pooling accounts or auto-promotion.

    ``portfolios`` maps strategy/portfolio name to a mapping containing at
    least ``metrics`` (or metrics fields directly). Each portfolio is compared
    independently; no virtual accounts are combined. Ranking is withheld when
    any portfolio lacks sufficient closed-trade evidence.
    """
    rows: list[dict] = []
    insufficient: list[str] = []
    for name in sorted(portfolios):
        item = dict(portfolios.get(name) or {})
        metrics = item.get("metrics") if isinstance(item.get("metrics"), Mapping) else item
        total = int(metrics.get("total_trades") or 0)
        is_insufficient = bool(metrics.get("insufficient_evidence")) or total < max(1, int(min_trades_for_evidence))
        reasons: list[str] = []
        if total == 0:
            reasons.append("No closed trades.")
        elif total < max(1, int(min_trades_for_evidence)):
            reasons.append(
                f"Only {total} closed trade(s); at least {min_trades_for_evidence} "
                "required for comparison evidence."
            )
        if metrics.get("insufficient_evidence") and not reasons:
            reasons.append("Portfolio metrics flagged insufficient evidence.")
        if is_insufficient:
            insufficient.append(name)
        rows.append({
            "strategy": name,
            "eligible": not is_insufficient,
            "insufficient_evidence": is_insufficient,
            "evidence_reasons": reasons,
            "total_trades": total,
            "winning_trades": int(metrics.get("winning_trades") or 0),
            "losing_trades": int(metrics.get("losing_trades") or 0),
            "win_rate": metrics.get("win_rate"),
            "gross_pnl_inr": metrics.get("gross_pnl_inr", 0.0),
            "fees_inr": metrics.get("fees_inr", 0.0),
            "net_pnl_inr": metrics.get("net_pnl_inr", 0.0),
            "profit_factor": metrics.get("profit_factor"),
            "expectancy_inr": metrics.get("expectancy_inr"),
            "return_pct": metrics.get("return_pct"),
            "max_drawdown_inr": metrics.get("max_drawdown_inr"),
            "open_positions": int(metrics.get("open_positions") or 0),
        })
    if not rows:
        status = "no_portfolios"
        note = "No strategy portfolios were supplied."
    elif len(insufficient) == len(rows):
        status = "insufficient_evidence"
        note = (
            "Insufficient closed-trade evidence for every portfolio; "
            "no ranking is produced."
        )
    elif insufficient:
        status = "partial_insufficient_evidence"
        note = (
            "Insufficient closed-trade evidence for: "
            + ", ".join(insufficient)
            + "; ranking is withheld."
        )
    else:
        status = "available"
        note = (
            "Closed-trade evidence available for every portfolio. "
            "Metrics are compared side by side; no strategy is promoted."
        )
    ranking: list[str] = []
    if status == "available":
        order = sorted(
            rows,
            key=lambda row: (
                -float(row.get("net_pnl_inr") or 0.0),
                -float(row.get("return_pct") or 0.0),
                row["strategy"],
            ),
        )
        ranking = [row["strategy"] for row in order]
    return {
        "comparison_status": status,
        "comparison_note": note,
        "insufficient_portfolios": insufficient,
        "min_trades_for_evidence": max(1, int(min_trades_for_evidence)),
        "portfolios": rows,
        "ranking": ranking,
        "ranking_withheld": not ranking,
        "promotion": "research_only_not_promoted",
        "auto_promoted": False,
        "disclosures": [
            "Each portfolio is compared independently; virtual accounts are never combined or offset.",
            "No strategy is automatically promoted to live or to another portfolio.",
            "Estimated charges and modeled slippage are included; actual contract-note charges are pending.",
        ],
    }
