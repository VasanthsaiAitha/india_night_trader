"""Strategy research service layer.

Read-only analytics over persisted PAPER research records plus two explicitly
supervised PAPER control/export actions:

* ``update_configuration`` only forwards validated strategy settings to the
  existing dashboard PAPER setup (no broker or order path).
* ``export_report`` builds the archival 15-section morning report and writes
  new JSON/CSV/HTML files without overwriting prior exports.

Every read method tolerates an empty/missing journal and never writes to it.
Monetary analysis is delegated to the Decimal analytics module; conversions
here are display-only rounding to INR paise.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Mapping, Optional
import sqlite3
import uuid

from backend.analytics.entry_validation_shadow import compare_sessions
from backend.analytics.strategy_research import compare_portfolios, compute_metrics
from backend.execution.paper.independent import (
    DEFAULT_EVALUATION_MODE,
    EVALUATION_MODES,
    INDEPENDENT_PORTFOLIO_DEFAULTS,
    resolve_portfolios,
)
from backend.execution.paper.strategy_bridge import (
    DEFAULT_STRATEGIES,
    validate_strategy_config,
)
from backend.persistence.research_journal import ResearchJournal
from backend.reporting.strategy_morning import (
    build_morning_report,
    write_morning_report,
)

UTC = timezone.utc

CATEGORY_DISCLOSURES = [
    "Strategy research records are simulated PAPER evidence only; no real orders exist.",
    "LIVE_AUTO is disabled and no research action promotes a strategy automatically.",
    "Metrics are computed per isolated portfolio with Decimal paise accounting; virtual accounts are never pooled.",
]


class ResearchNotFound(LookupError):
    """Requested research session, portfolio, trade or export does not exist."""


def _inr(paise) -> Optional[float]:
    if paise is None:
        return None
    try:
        value = Decimal(str(int(paise))) / Decimal(100)
        return float(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _paise_from_inr(value) -> Optional[int]:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
        if not amount.is_finite():
            return None
        return int((amount * Decimal(100)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return None


def _defaults_json() -> dict[str, float | int]:
    result: dict[str, float | int] = {}
    for key, value in INDEPENDENT_PORTFOLIO_DEFAULTS.items():
        result[key] = int(value) if isinstance(value, int) else float(value)
    return result


def _empty_metrics(starting_capital_paise: Optional[int] = None) -> dict:
    starting = int(starting_capital_paise or 0)
    return compute_metrics(
        [],
        starting_capital_paise=starting,
        equity_curve_paise=[],
        open_positions=0,
        fees_paid_paise=0,
        realized_pnl_paise=0,
    )


def _monitor_from_journal_row(
    row: Mapping, *, live: bool = False, source: str = "journal"
) -> dict:
    metrics = _metrics_from_row(row)
    monitor = {
        "strategy": row["strategy"],
        "portfolio": row["portfolio"],
        "session_id": row.get("session_id"),
        "source": source,
        "live": live,
        "settings": dict(row.get("settings") or {}),
        "starting_capital_paise": row.get("starting_capital_paise"),
        "starting_capital_inr": _inr(row.get("starting_capital_paise")),
        "cash_paise": row.get("cash_paise"),
        "cash_inr": _inr(row.get("cash_paise")),
        "equity_paise": row.get("equity_paise"),
        "equity_inr": _inr(row.get("equity_paise")),
        "realized_pnl_paise": row.get("realized_pnl_paise"),
        "realized_pnl_inr": _inr(row.get("realized_pnl_paise")),
        "unrealized_pnl_paise": row.get("unrealized_pnl_paise"),
        "unrealized_pnl_inr": _inr(row.get("unrealized_pnl_paise")),
        "fees_paid_paise": row.get("fees_paid_paise"),
        "fees_paid_inr": _inr(row.get("fees_paid_paise")),
        "peak_equity_paise": row.get("peak_equity_paise"),
        "max_drawdown_paise": row.get("max_drawdown_paise"),
        "open_positions": int(row.get("open_positions") or 0),
        "closed_trades": int(row.get("closed_trades") or 0),
        "metrics": metrics,
        "metrics_available": bool(metrics),
        "status": dict(row.get("engine") or {}),
        "engine": dict(row.get("engine") or {}),
        "performance": dict(row.get("performance") or {}),
        "updated_at": row.get("updated_at"),
    }
    if not metrics:
        monitor["metrics_unavailable_reason"] = (
            "Stored portfolio analytics are unavailable; no zero-filled metrics were fabricated."
        )
    return monitor


def _metrics_from_row(row: Mapping) -> dict:
    # Journal rows do not store trades inline; callers that need exact
    # recomputation use ResearchService._portfolio_metrics. The monitor keeps
    # missing analytics explicitly empty instead of substituting zero metrics.
    stored = row.get("analytics")
    if isinstance(stored, Mapping) and stored:
        return dict(stored)
    return {}


class ResearchService:
    """Query, explain and export persisted PAPER strategy research."""

    def __init__(
        self,
        journal: Optional[ResearchJournal] = None,
        *,
        reports_root=None,
        now_fn=None,
    ):
        self.journal = journal or ResearchJournal()
        self.reports_root = (
            Path(reports_root)
            if reports_root is not None
            else self.journal.path.parent / "reports"
        )
        self._now_fn = now_fn

    # ------------------------------------------------------------ clock
    def _now(self) -> datetime:
        if self._now_fn is not None:
            value = self._now_fn()
            if value.tzinfo is None:
                return value.replace(tzinfo=UTC)
            return value.astimezone(UTC)
        return datetime.now(UTC)

    # ------------------------------------------------------------ config
    def configuration(self, dashboard_paper=None) -> dict:
        raw = None
        saved = False
        if dashboard_paper is not None:
            config = getattr(dashboard_paper, "config", None)
            if isinstance(config, Mapping):
                raw = config.get("strategy")
                saved = isinstance(raw, Mapping)
        if isinstance(raw, Mapping):
            resolved = validate_strategy_config(dict(raw))
            source = "dashboard_setup"
        else:
            resolved = validate_strategy_config(None)
            source = "defaults"
        names = list(resolved["strategies"])
        overrides = dict(resolved.get("portfolios") or {})
        portfolio_settings = resolve_portfolios(names, overrides)
        modes = list(EVALUATION_MODES)
        evaluation_mode = resolved["evaluation_mode"]
        return {
            "enabled": bool(resolved["enabled"]),
            "saved": saved,
            "source": source,
            "evaluation_mode": evaluation_mode,
            "default_evaluation_mode": DEFAULT_EVALUATION_MODE,
            "available_evaluation_modes": modes,
            "signal_mode": resolved["signal_mode"],
            "strategies": names,
            "max_concurrent_positions": resolved["max_concurrent_positions"],
            "live_symbols": list(resolved.get("live_symbols") or []),
            "portfolios": {
                name: settings.to_dict()
                for name, settings in portfolio_settings.items()
            },
            "portfolio_overrides": overrides,
            "defaults": _defaults_json(),
            "portfolios_active": evaluation_mode == "independent",
            "paper_only": True,
            "live_auto_enabled": False,
            "disclosures": [
                "PAPER is the default execution mode; LIVE_AUTO remains disabled.",
                "Independent mode gives each strategy its own virtual PAPER sleeve; accounts are never pooled.",
                "Shared mode is preserved as the default evaluation mode for existing setups.",
                "No strategy is promoted automatically from research to live trading.",
            ],
        }

    def update_configuration(self, dashboard_paper, payload: Mapping) -> dict:
        """Validate and apply strategy settings through the PAPER setup."""
        if dashboard_paper is None:
            raise ValueError("Dashboard PAPER setup is not configured.")
        update = dict(payload)
        if "portfolios" in update and update["portfolios"] is None:
            update["portfolios"] = {}
        dashboard_paper.update_strategy(update)
        return self.configuration(dashboard_paper)

    # ------------------------------------------------------------ session scope
    def _latest_session_record(self, *, include_report: bool = False) -> Optional[dict]:
        sessions = self.journal.list_sessions(limit=1)
        if not sessions:
            return None
        return self.journal.get_session(
            sessions[0]["session_id"], include_report=include_report
        )

    def _resolve_session(self, session_id: Optional[str]) -> Optional[dict]:
        if session_id:
            record = self.journal.get_session(session_id, include_report=False)
            if record is None:
                raise ResearchNotFound(f"Unknown research session: {session_id}")
            return record
        return self._latest_session_record(include_report=False)

    def _require_session(self, session_id: Optional[str]) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            raise ResearchNotFound("No research session has been recorded yet.")
        return record

    # ------------------------------------------------------------ metrics
    def _portfolio_metrics(self, session_id: str, rows: list[dict]) -> dict[str, dict]:
        trades_by_portfolio: dict[str, list[dict]] = {}
        equity = self.journal.equity_history(session_id).get("portfolios", {})
        for row in rows:
            name = row["strategy"]
            stored = row.get("analytics")
            if isinstance(stored, Mapping) and stored:
                metrics = dict(stored)
            else:
                trades = trades_by_portfolio.setdefault(
                    name,
                    self.journal.list_trades(session_id, strategy=name, limit=5000),
                )
                points = equity.get(name) or []
                metrics = compute_metrics(
                    trades,
                    starting_capital_paise=row.get("starting_capital_paise", 0),
                    equity_curve_paise=[p["equity_paise"] for p in points],
                    open_positions=row.get("open_positions", 0),
                    unrealized_pnl_paise=row.get("unrealized_pnl_paise"),
                    fees_paid_paise=row.get("fees_paid_paise"),
                    realized_pnl_paise=row.get("realized_pnl_paise"),
                )
            row["metrics"] = metrics
        return {row["strategy"]: row["metrics"] for row in rows}

    def _comparison_for(self, metrics_map: Mapping[str, Mapping]) -> dict:
        return compare_portfolios({
            name: {"metrics": metrics} for name, metrics in metrics_map.items()
        })

    # ------------------------------------------------------------ status
    def status(self, dashboard_paper=None, *, controller=None) -> dict:
        config = self.configuration(dashboard_paper)
        if controller is None and dashboard_paper is not None:
            controller = getattr(dashboard_paper, "controller", None)
        live_status = None
        controller_status_error = None
        if controller is not None:
            try:
                live_status = controller.status()
            except (OSError, sqlite3.Error, TypeError, ValueError, KeyError) as exc:
                # Polling stays resilient to known local state/read failures,
                # but programming errors (RuntimeError/AttributeError/etc.) are
                # not swallowed and remain visible to diagnostics.
                live_status = None
                controller_status_error = type(exc).__name__
        strategy_live = {}
        if isinstance(live_status, Mapping) and isinstance(live_status.get("strategy"), Mapping):
            strategy_live = dict(live_status["strategy"])

        state = str(live_status.get("state")) if isinstance(live_status, Mapping) else "idle"
        live = state in ("running", "stopping")
        evaluation_mode = (
            strategy_live.get("evaluation_mode") or config["evaluation_mode"]
        )
        signal_mode = strategy_live.get("signal_mode") or config["signal_mode"]
        session_id = strategy_live.get("session_id")
        latest_id = None
        all_sessions = self.journal.list_sessions(limit=1000)
        if all_sessions:
            latest_id = all_sessions[0]["session_id"]
        latest_rows: list[dict] = []
        latest_row_map: dict[str, dict] = {}
        if latest_id:
            latest_rows = self.journal.list_portfolios(latest_id)
            latest_row_map = {row["strategy"]: row for row in latest_rows}

        portfolios: list[dict] = []
        live_portfolios = strategy_live.get("portfolios")
        if isinstance(live_portfolios, Mapping) and live_portfolios:
            source = "live_controller" if live else "controller_snapshot"
            for name, item in sorted(live_portfolios.items()):
                if not isinstance(item, Mapping):
                    continue
                journal_row = latest_row_map.get(name)
                monitor = self._monitor_from_live(
                    name, item, journal_row,
                    live=live, source=source,
                    session_id=session_id or latest_id,
                )
                portfolios.append(monitor)
        elif latest_rows:
            source = "journal"
            portfolios = [
                _monitor_from_journal_row(row, live=False, source=source)
                for row in latest_rows
            ]
        else:
            for name, settings in sorted(config["portfolios"].items()):
                starting = _paise_from_inr(settings["starting_capital_inr"]) or 0
                metrics = _empty_metrics(starting)
                portfolios.append({
                    "strategy": name,
                    "portfolio": name,
                    "session_id": None,
                    "source": "configuration",
                    "live": False,
                    "settings": dict(settings),
                    "starting_capital_paise": starting,
                    "starting_capital_inr": _inr(starting),
                    "cash_paise": starting,
                    "cash_inr": _inr(starting),
                    "equity_paise": starting,
                    "equity_inr": _inr(starting),
                    "realized_pnl_paise": 0,
                    "realized_pnl_inr": 0.0,
                    "unrealized_pnl_paise": 0,
                    "unrealized_pnl_inr": 0.0,
                    "fees_paid_paise": 0,
                    "fees_paid_inr": 0.0,
                    "peak_equity_paise": starting,
                    "max_drawdown_paise": 0,
                    "open_positions": 0,
                    "closed_trades": 0,
                    "metrics": metrics,
                    "status": {},
                    "engine": {},
                    "performance": {},
                    "updated_at": None,
                })

        outcome = strategy_live.get("outcome")
        if not isinstance(outcome, Mapping):
            outcome = {}
        scan = strategy_live.get("scan") if isinstance(strategy_live.get("scan"), Mapping) else None
        return {
            "enabled": bool(live_status.get("enabled", True)) if isinstance(live_status, Mapping) else False,
            "state": state,
            "paused": bool(live_status.get("paused", False)) if isinstance(live_status, Mapping) else False,
            "error": live_status.get("error") if isinstance(live_status, Mapping) else None,
            "evaluation_mode": evaluation_mode,
            "signal_mode": signal_mode,
            "session_id": session_id,
            "strategies": list(strategy_live.get("strategies") or config["strategies"]),
            "live": live,
            "outcome": dict(outcome),
            "scan": dict(scan) if scan else None,
            "scan_error": strategy_live.get("scan_error"),
            "quote_source": strategy_live.get("quote_source"),
            "data_source": strategy_live.get("data_source"),
            "rejections_count": int(strategy_live.get("rejections_count") or 0),
            "portfolios": portfolios,
            "latest_session_id": latest_id,
            "journal_session_count": len(all_sessions),
            "accounting_note": strategy_live.get("accounting_note"),
            "controller_status_error": controller_status_error,
            "system_health": live_status.get("system_health") if isinstance(live_status, Mapping) else None,
            "disclosures": list(CATEGORY_DISCLOSURES),
        }

    def _monitor_from_live(
        self,
        name: str,
        item: Mapping,
        journal_row: Optional[Mapping],
        *,
        live: bool,
        source: str,
        session_id: Optional[str],
    ) -> dict:
        base = (
            _monitor_from_journal_row(journal_row, live=live, source=source)
            if journal_row is not None
            else {
                "strategy": name,
                "portfolio": name,
                "session_id": session_id,
                "source": source,
                "live": live,
                "settings": {},
                "starting_capital_paise": None,
                "cash_paise": None,
                "equity_paise": None,
                "realized_pnl_paise": None,
                "unrealized_pnl_paise": None,
                "fees_paid_paise": None,
                "peak_equity_paise": None,
                "max_drawdown_paise": None,
                "open_positions": None,
                "closed_trades": None,
                "metrics": {},
                "status": {},
                "engine": {},
                "performance": {},
                "updated_at": None,
            }
        )
        settings = dict(item.get("settings") or base.get("settings") or {})
        analytics = item.get("analytics")
        if not isinstance(analytics, Mapping) or not analytics:
            analytics = base.get("metrics")
        metrics = dict(analytics) if isinstance(analytics, Mapping) and analytics else {}
        engine = dict(item.get("engine") or base.get("engine") or {})
        performance = dict(item.get("performance") or base.get("performance") or {})

        starting_paise = base.get("starting_capital_paise")
        from_engine = _paise_from_inr(
            engine.get("starting_capital_inr", settings.get("starting_capital_inr"))
        )
        if from_engine is not None:
            starting_paise = from_engine
        cash_paise = _paise_from_inr(engine.get("cash_inr"))
        if cash_paise is None:
            cash_paise = base.get("cash_paise")
        realized_paise = _paise_from_inr(
            engine.get("realized_pnl_inr", metrics.get("realized_pnl_inr"))
        )
        if realized_paise is None:
            realized_paise = base.get("realized_pnl_paise")
        fees_paise = _paise_from_inr(
            engine.get("fees_paid_inr", metrics.get("fees_paid_inr"))
        )
        if fees_paise is None:
            fees_paise = base.get("fees_paid_paise")
        unrealized_paise = _paise_from_inr(metrics.get("unrealized_pnl_inr"))
        if unrealized_paise is None:
            unrealized_paise = base.get("unrealized_pnl_paise")
        equity_paise = item.get("equity_paise")
        if equity_paise is None:
            equity_paise = base.get("equity_paise")
        drawdown_paise = base.get("max_drawdown_paise")
        if drawdown_paise is None:
            drawdown_paise = _paise_from_inr(metrics.get("max_drawdown_inr"))
        peak_paise = base.get("peak_equity_paise")
        open_positions = item.get("open_positions")
        if not isinstance(open_positions, int):
            open_positions = base.get("open_positions")
        closed_trades = metrics.get("total_trades")
        if not isinstance(closed_trades, int):
            closed_trades = base.get("closed_trades")
        base.update({
            "strategy": name,
            "portfolio": name,
            "session_id": session_id or base.get("session_id"),
            "source": source,
            "live": live,
            "settings": settings,
            "starting_capital_paise": starting_paise,
            "starting_capital_inr": _inr(starting_paise),
            "cash_paise": cash_paise,
            "cash_inr": _inr(cash_paise),
            "equity_paise": equity_paise,
            "equity_inr": _inr(equity_paise),
            "realized_pnl_paise": realized_paise,
            "realized_pnl_inr": _inr(realized_paise),
            "unrealized_pnl_paise": unrealized_paise,
            "unrealized_pnl_inr": _inr(unrealized_paise),
            "fees_paid_paise": fees_paise,
            "fees_paid_inr": _inr(fees_paise),
            "peak_equity_paise": peak_paise,
            "max_drawdown_paise": drawdown_paise,
            "open_positions": open_positions,
            "closed_trades": closed_trades,
            "metrics": metrics,
            "metrics_available": bool(metrics),
            "status": engine,
            "engine": engine,
            "performance": performance,
        })
        if not metrics:
            base["metrics_unavailable_reason"] = (
                "Stored portfolio analytics are unavailable; no zero-filled metrics were fabricated."
            )
        else:
            base.pop("metrics_unavailable_reason", None)
        return base

    # ------------------------------------------------------------ portfolios
    def portfolios(self, session_id: Optional[str] = None) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            return {"session_id": None, "count": 0, "portfolios": []}
        resolved = record["session_id"]
        rows = self.journal.list_portfolios(resolved)
        self._portfolio_metrics(resolved, rows)
        return {
            "session_id": resolved,
            "count": len(rows),
            "portfolios": rows,
        }

    def portfolio(self, strategy: str, session_id: Optional[str] = None) -> dict:
        record = self._require_session(session_id)
        resolved = record["session_id"]
        rows = self.journal.list_portfolios(resolved)
        metrics_map = self._portfolio_metrics(resolved, rows)
        row = next((item for item in rows if item["strategy"] == strategy), None)
        if row is None:
            raise ResearchNotFound(
                f"Portfolio {strategy!r} not found in session {resolved}."
            )
        comparison = self._comparison_for(metrics_map)
        comparison_row = next(
            (item for item in comparison.get("portfolios", [])
             if item["strategy"] == strategy),
            None,
        )
        trades = self.journal.list_trades(resolved, strategy=strategy, limit=5000)
        fills = self.journal.list_fills(resolved, strategy=strategy, limit=5000)
        equity = self.journal.equity_history(resolved).get("portfolios", {}).get(strategy, [])
        return {
            "session_id": resolved,
            "portfolio": row,
            "metrics": row["metrics"],
            "comparison_row": comparison_row,
            "trades": trades,
            "fills": fills,
            "equity": equity,
            "disclosures": list(CATEGORY_DISCLOSURES),
        }

    # ------------------------------------------------------------ analytics
    def metrics(self, session_id: Optional[str] = None) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            comparison = self._comparison_for({})
            return {
                "session_id": None,
                "metrics": {},
                "comparison": comparison,
                "accounting": "decimal_paise",
                "notes": [
                    "No research session has been recorded yet; metrics are unavailable.",
                ],
            }
        resolved = record["session_id"]
        rows = self.journal.list_portfolios(resolved)
        metrics_map = self._portfolio_metrics(resolved, rows)
        return {
            "session_id": resolved,
            "metrics": metrics_map,
            "comparison": self._comparison_for(metrics_map),
            "accounting": "decimal_paise",
            "notes": [
                "Closed round trips are the unit of realized performance; entry and exit fees are counted once.",
                "Modeled slippage is embedded in simulated fill prices and never subtracted twice.",
                "Unavailable metrics are explicit nulls with reasons under unavailable_metrics.",
            ],
        }

    def comparison(self, session_id: Optional[str] = None) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            payload = self._comparison_for({})
            payload["session_id"] = None
            return payload
        resolved = record["session_id"]
        rows = self.journal.list_portfolios(resolved)
        metrics_map = self._portfolio_metrics(resolved, rows)
        payload = self._comparison_for(metrics_map)
        payload["session_id"] = resolved
        return payload

    def equity_history(self, session_id: Optional[str] = None) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            return {"session_id": None, "portfolios": {}}
        return self.journal.equity_history(record["session_id"])

    # ------------------------------------------------------------ trades etc.
    def trades(
        self,
        session_id: Optional[str] = None,
        *,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        exit_reason: Optional[str] = None,
        limit: int = 500,
    ) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            return {"session_id": None, "count": 0, "trades": []}
        rows = self.journal.list_trades(
            record["session_id"],
            strategy=strategy,
            symbol=symbol.upper() if symbol else None,
            exit_reason=exit_reason,
            limit=limit,
        )
        return {"session_id": record["session_id"], "count": len(rows), "trades": rows}

    def signals(
        self,
        session_id: Optional[str] = None,
        *,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        limit: int = 1000,
    ) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            return {"session_id": None, "count": 0, "signals": []}
        rows = self.journal.list_signals(
            record["session_id"],
            strategy=strategy,
            symbol=symbol.upper() if symbol else None,
            side=side.upper() if side else None,
            limit=limit,
        )
        return {"session_id": record["session_id"], "count": len(rows), "signals": rows}

    def rejections(
        self,
        session_id: Optional[str] = None,
        *,
        category: Optional[str] = None,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        limit: int = 1000,
    ) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            return {
                "session_id": None,
                "total": 0,
                "by_category": {},
                "by_strategy": {},
                "top_reasons": [],
                "rejections": [],
                "disclosures": list(CATEGORY_DISCLOSURES),
            }
        resolved = record["session_id"]
        summary = self.journal.rejection_summary(resolved)
        rows = self.journal.list_rejections(
            resolved, category=category, strategy=strategy,
            symbol=symbol.upper() if symbol else None, limit=limit,
        )
        return {
            "session_id": resolved,
            **summary,
            "rejections": rows,
            "disclosures": list(CATEGORY_DISCLOSURES),
        }

    def explain_trade(
        self, trade_key_value: str, *, session_id: Optional[str] = None
    ) -> dict:
        trade = self.journal.get_trade(trade_key_value, session_id=session_id)
        if trade is None:
            raise ResearchNotFound(
                f"Trade {trade_key_value!r} was not found in the research journal."
            )
        resolved = trade["session_id"]
        record = self._require_session(resolved)
        rows = self.journal.list_portfolios(resolved)
        metrics_map = self._portfolio_metrics(resolved, rows)
        portfolio_row = next(
            (
                row for row in rows
                if row["strategy"] == trade["strategy"]
                or row["portfolio"] == trade["portfolio"]
            ),
            None,
        )
        if portfolio_row is None:
            raise ResearchNotFound(
                f"Portfolio record missing for trade {trade_key_value!r}."
            )
        signals = self.journal.list_signals(
            resolved,
            strategy=trade["strategy"],
            symbol=trade["symbol"],
            limit=500,
        )
        buys = [item for item in signals if str(item.get("side") or "").upper() == "BUY"]
        candidates = buys or signals
        best_signal = None
        if candidates:
            best_signal = sorted(
                candidates,
                key=lambda item: (
                    str(item.get("observed_at") or ""),
                    float(item.get("confidence") or 0.0),
                    str(item.get("signal_key") or ""),
                ),
                reverse=True,
            )[0]
        fills = [
            item for item in self.journal.list_fills(
                resolved, symbol=trade["symbol"], limit=500
            )
            if item.get("strategy") == trade["strategy"]
            or item.get("portfolio") == trade["portfolio"]
        ]
        rejections_all = self.journal.list_rejections(
            resolved, strategy=trade["strategy"], symbol=trade["symbol"], limit=200
        )
        related_rejections = [
            item for item in rejections_all
            if item.get("symbol") in (None, trade["symbol"])
        ]
        gross = int(trade["gross_pnl_paise"])
        entry_fee = int(trade["entry_fee_paise"])
        exit_fee = int(trade["exit_fee_paise"])
        net = int(trade["net_pnl_paise"])
        accounting = {
            "entry_price_inr": _inr(trade["entry_price_paise"]),
            "exit_price_inr": _inr(trade["exit_price_paise"]),
            "quantity": int(trade["quantity"]),
            "gross_pnl_inr": _inr(gross),
            "gross_pnl_paise": gross,
            "entry_fee_inr": _inr(entry_fee),
            "entry_fee_paise": entry_fee,
            "exit_fee_inr": _inr(exit_fee),
            "exit_fee_paise": exit_fee,
            "total_fees_inr": _inr(entry_fee + exit_fee),
            "total_fees_paise": entry_fee + exit_fee,
            "net_pnl_inr": _inr(net),
            "net_pnl_paise": net,
            "formula": (
                "gross_pnl_paise = (exit_price_paise - entry_price_paise) * quantity; "
                "net_pnl_paise = gross_pnl_paise - entry_fee_paise - exit_fee_paise. "
                "Modeled slippage is already embedded in simulated fill prices."
            ),
            "slippage_double_counted": False,
            "charges_estimated": True,
        }
        exit_reason = str(trade.get("exit_reason") or "unspecified")
        exit_meanings = {
            "stop": "Simulated stop-loss exit triggered when the bid reached the position stop level.",
            "target": "Simulated target exit triggered when the bid reached the position target level.",
            "mis_cutoff": "Mandatory 15:05 IST MIS intraday cutoff exit using a fresh validated bid.",
            "session_exit": "Scheduled intraday exit time reached using a fresh validated bid.",
            "session_close": "Configured session close reached using a fresh validated bid.",
            "strategy_exit": "Strategy produced an opposing exit action for this simulated position.",
        }
        exit_explanation = exit_meanings.get(
            exit_reason,
            f"Recorded exit reason: {exit_reason}. No other exit rationale was stored.",
        )
        entry_explanation = (
            f"{trade['strategy']} opened a simulated BUY position in {trade['symbol']} "
            f"for {int(trade['quantity'])} share(s) at INR {_inr(trade['entry_price_paise']):.2f}."
        )
        if best_signal is not None:
            signal_reason = best_signal.get("reason") or "no reason text recorded"
            confidence = best_signal.get("confidence")
            confidence_text = (
                f" (confidence {float(confidence):.2f})"
                if confidence is not None else ""
            )
            entry_explanation += (
                f" Matching observed {best_signal['strategy']} {best_signal['side']} signal: "
                f"{signal_reason}{confidence_text}."
            )
            if best_signal.get("entry_paise") is not None:
                entry_explanation += (
                    f" Signal entry INR {_inr(best_signal['entry_paise']):.2f}, "
                    f"stop INR {_inr(best_signal.get('stop_paise'))}, "
                    f"target INR {_inr(best_signal.get('target_paise'))}."
                )
        else:
            entry_explanation += (
                " No matching observed strategy signal row was stored; the entry is "
                "attributed only to the recorded PAPER trade ledger."
            )
        settings = dict(portfolio_row.get("settings") or {})
        metrics = dict(metrics_map.get(portfolio_row["strategy"]) or {})
        provenance = {
            "session_id": resolved,
            "classification": record.get("classification"),
            "data_label": record.get("data_label"),
            "evaluation_mode": record.get("evaluation_mode"),
            "signal_mode": record.get("signal_mode"),
            "session_date": record.get("session_date"),
            "signal_date": record.get("signal_date"),
            "completion_status": record.get("completion_status"),
            "outcome_status": record.get("outcome_status"),
            "paper_only": True,
            "live_auto_enabled": False,
            "real_orders_submitted": 0,
            "journal_path": str(self.journal.path),
        }
        return {
            "session_id": resolved,
            "trade_key": trade["trade_key"],
            "trade": trade,
            "portfolio": portfolio_row,
            "metrics": metrics,
            "signal": best_signal,
            "signals": signals,
            "fills": fills,
            "related_rejections": related_rejections,
            "portfolio_settings": settings,
            "accounting": accounting,
            "entry_explanation": entry_explanation,
            "exit_explanation": exit_explanation,
            "provenance": provenance,
            "metrics_snapshot": {
                "total_trades": metrics.get("total_trades"),
                "win_rate": metrics.get("win_rate"),
                "net_pnl_inr": metrics.get("net_pnl_inr"),
                "fees_inr": metrics.get("fees_inr"),
                "profit_factor": metrics.get("profit_factor"),
                "evidence_level": metrics.get("evidence_level"),
                "insufficient_evidence": metrics.get("insufficient_evidence"),
                "unavailable_metrics": metrics.get("unavailable_metrics", {}),
            },
            "disclosures": [
                "This explanation restates recorded simulated PAPER evidence; it is not investment advice.",
                "Entry/exit sizes and levels come from the PAPER decision engine limits, not a broker recommendation.",
                "Estimated charges are modeled and have not been reconciled to a contract note.",
            ],
            "investment_advice": False,
        }

    # ------------------------------------------------------------ sessions
    def sessions(
        self,
        *,
        limit: int = 100,
        classification: Optional[str] = None,
        completion_status: Optional[str] = None,
        is_live_paper: Optional[bool] = None,
    ) -> dict:
        rows = self.journal.list_sessions(
            limit=limit,
            classification=classification,
            completion_status=completion_status,
            is_live_paper=is_live_paper,
        )
        return {
            "count": len(rows),
            "sessions": rows,
            "filters": {
                "limit": limit,
                "classification": classification,
                "completion_status": completion_status,
                "is_live_paper": is_live_paper,
            },
        }

    def session_detail(
        self, session_id: str, *, include_report: bool = False
    ) -> dict:
        record = self.journal.get_session(session_id, include_report=include_report)
        if record is None:
            raise ResearchNotFound(f"Unknown research session: {session_id}")
        rows = record.get("portfolios") or []
        self._portfolio_metrics(record["session_id"], rows)
        record["portfolios"] = rows
        if include_report:
            report = self.journal.get_report(record["session_id"])
            record["report"] = report
        return record

    # ------------------------------------------------------------ market data
    def entry_validation_shadow(self, session_id: Optional[str] = None) -> dict:
        resolved, cohort, sessions = self.journal.entry_shadow_sessions(session_id)
        if session_id and not resolved:
            raise ResearchNotFound(f"Research session {session_id} was not found.")
        return {
            "session_id": resolved,
            "cohort": cohort,
            "capture_available": any(row["session_id"] == resolved for row in sessions),
            **compare_sessions(sessions, resolved),
        }

    def market_data(self, session_id: Optional[str] = None) -> dict:
        record = self._resolve_session(session_id)
        if record is None:
            payload = self.journal.market_data_health(session_id)
            payload["disclosures"] = [
                "No market-data health rows have been recorded yet.",
                "Completed candles only; no fabricated candles or look-ahead values are used.",
            ]
            return payload
        payload = self.journal.market_data_health(record["session_id"])
        payload["disclosures"] = [
            "Market data provenance is per symbol and per session; synthetic, historical cache and live PAPER data are distinguished.",
            "Stale, malformed, incomplete or missing bars/quotes are rejected with explicit reasons and never fabricated.",
            "PAPER decisions never use the research holdout; holdout_touched is reported explicitly.",
        ]
        return payload

    # ------------------------------------------------------------ exports
    def export_report(
        self,
        session_id: Optional[str] = None,
        *,
        include_report: bool = False,
        generated_at: Optional[str] = None,
        export_id: Optional[str] = None,
    ) -> dict:
        record = self._require_session(session_id)
        resolved = record["session_id"]
        report = self.journal.get_report(resolved)
        if not isinstance(report, Mapping):
            raise ResearchNotFound(
                f"Report payload for research session {resolved} is unavailable."
            )
        stamp = generated_at or self._now().isoformat()
        equity = self.journal.equity_history(resolved).get("portfolios")
        payload = build_morning_report(
            report,
            session_id=resolved,
            generated_at=stamp,
            classification=record.get("classification"),
            completion_status=record.get("completion_status"),
            provenance={
                "journal_path": str(self.journal.path),
                "recorded_at": record.get("recorded_at"),
                "first_recorded_at": record.get("first_recorded_at"),
                "report_source": record.get("source"),
                "exported_via": "strategy_research_api",
                "session_provenance": record.get("provenance") or {},
            },
            equity_history=equity,
        )
        new_export_id = export_id or f"exp-{uuid.uuid4().hex[:20]}"
        written = write_morning_report(
            payload,
            self.reports_root,
            generated_at=stamp,
            export_id=new_export_id,
        )
        db_record = {
            "export_id": written["export_id"],
            "session_id": resolved,
            "generated_at": written["generated_at"],
            "session_date": payload.get("session_date") or record.get("session_date"),
            "classification": payload.get("classification") or record.get("classification"),
            "completion_status": (
                payload.get("completion_status") or record.get("completion_status")
            ),
            "report_sha256": written["report_sha256"],
            "json_path": written["json_path"],
            "csv_path": written["csv_path"],
            "html_path": written["html_path"],
            "sections": written["sections"],
            "formats": written["formats"],
        }
        stored = self.journal.record_export(db_record)
        sections = [
            {
                "order": section.get("order"),
                "section_id": section["id"],
                "title": section.get("title"),
                "status": section.get("status"),
                "summary": section.get("summary"),
            }
            for section in payload.get("sections", [])
        ]
        downloads = {
            fmt: f"/api/strategy-research/reports/{stored['export_id']}/download/{fmt}"
            for fmt in ("json", "csv", "html")
        }
        result = {
            "export": stored,
            "section_count": len(sections),
            "sections": sections,
            "downloads": downloads,
        }
        if include_report:
            result["morning_report"] = payload
        return result

    def exports(self, session_id: Optional[str] = None) -> dict:
        rows = self.journal.list_exports(session_id)
        return {"count": len(rows), "exports": rows}

    def export_record(self, export_id: str) -> dict:
        record = self.journal.get_export(export_id)
        if record is None:
            raise ResearchNotFound(f"Unknown report export: {export_id}")
        return record

    def download_export(self, export_id: str, fmt: str) -> dict:
        if fmt not in ("json", "csv", "html"):
            raise ResearchNotFound(f"Unsupported report export format: {fmt}")
        record = self.journal.get_export(export_id)
        if record is None:
            raise ResearchNotFound(f"Unknown report export: {export_id}")
        raw_path = record.get(f"{fmt}_path")
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise ResearchNotFound(
                f"Report export file for {export_id} ({fmt}) is missing."
            )
        try:
            root = self.reports_root.resolve()
            path = Path(raw_path).resolve()
        except (OSError, RuntimeError, ValueError):
            raise ResearchNotFound(
                f"Report export file for {export_id} ({fmt}) could not be verified."
            ) from None
        if not path.is_relative_to(root):
            raise ResearchNotFound(
                f"Report export file for {export_id} ({fmt}) is outside the configured reports directory."
            )
        if not path.is_file():
            raise ResearchNotFound(
                f"Report export file for {export_id} ({fmt}) is missing."
            )
        media = {
            "json": "application/json; charset=utf-8",
            "csv": "text/csv; charset=utf-8",
            "html": "text/html; charset=utf-8",
        }[fmt]
        return {
            "export": record,
            "format": fmt,
            "filename": f"strategy-research-{record['session_id']}-{export_id}.{fmt}",
            "media_type": media,
            "content": path.read_bytes(),
        }
