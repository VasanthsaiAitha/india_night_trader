"""SQLite persistence for PAPER strategy research sessions and reports.

The research journal stores simulated PAPER research snapshots only. It never
stores broker credentials, session tokens or real order identifiers. Repeated
writes of the same report content are deduplicated; distinct sessions and
prior reports are preserved rather than overwritten.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Mapping, Optional

from backend.core.file_io import canonical
from backend.core.paths import ROOT
from backend.persistence.research_schema import SCHEMA

UTC = timezone.utc
DEFAULT_RESEARCH_DB = ROOT / "output" / "research" / "research.sqlite3"


def _sha(value) -> str:
    payload = canonical(value) if isinstance(value, (dict, list, str, int, float, bool)) or value is None else str(value)
    if not isinstance(payload, (str, bytes)):
        payload = json.dumps(value, sort_keys=True, default=str)
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _iso(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _utc_iso(value) -> Optional[str]:
    """Normalize a trade timestamp to UTC ISO where parseable."""
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return text
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(timezone.utc)
    return parsed.isoformat()


def _int(value, default: int = 0) -> int:
    try:
        return int(Decimal(str(value)))
    except Exception:
        return default


def _json(value, default=None) -> str:
    return json.dumps(value if value is not None else default, sort_keys=True, default=str)


def _loads(value, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def classify_report(report: Mapping, *, source: str = "paper_report") -> dict:
    """Classify a PAPER report without overstating its evidence."""
    strategy = report.get("strategy") if isinstance(report.get("strategy"), Mapping) else {}
    state = report.get("state") if isinstance(report.get("state"), Mapping) else {}
    config = report.get("config") if isinstance(report.get("config"), Mapping) else {}
    config_strategy = config.get("strategy") if isinstance(config.get("strategy"), Mapping) else {}
    outcome = state.get("session_outcome") if isinstance(state.get("session_outcome"), Mapping) else {}
    data_label = report.get("data_label")
    has_strategy = bool(strategy)
    signal_mode = (
        strategy.get("signal_mode") or config_strategy.get("signal_mode")
        if has_strategy else None
    )
    evaluation_mode = (
        strategy.get("evaluation_mode") or config_strategy.get("evaluation_mode")
        if has_strategy else None
    )
    if evaluation_mode is None and has_strategy:
        evaluation_mode = "shared"
    outcome_status = str(outcome.get("status") or "unknown")
    completion_status = outcome_status if outcome_status in ("running", "complete", "incomplete") else "unknown"
    if data_label == "synthetic":
        classification = "synthetic_paper"
    elif has_strategy and signal_mode == "live":
        classification = "live_paper"
    elif has_strategy:
        classification = "historical_cache_paper"
    else:
        classification = "historical_replay"
    strategies = strategy.get("strategies") if has_strategy else None
    if not isinstance(strategies, list):
        strategies = config_strategy.get("strategies") if isinstance(config_strategy.get("strategies"), list) else []
    daily = state.get("daily") if isinstance(state.get("daily"), Mapping) else {}
    session_date = (
        strategy.get("session_date")
        or report.get("session_date")
        or daily.get("date")
    )
    signal_date = strategy.get("as_of") or strategy.get("signal_date") or report.get("signal_date")
    return {
        "classification": classification,
        "data_label": data_label,
        "evaluation_mode": evaluation_mode,
        "signal_mode": signal_mode,
        "session_date": _iso(session_date),
        "signal_date": _iso(signal_date),
        "outcome_status": outcome_status,
        "outcome_detail": str(outcome.get("detail") or ""),
        "completion_status": completion_status,
        "is_synthetic": int(data_label == "synthetic"),
        "is_live_paper": int(classification == "live_paper"),
        "is_incomplete": int(completion_status != "complete"),
        "strategies": [str(item) for item in strategies],
        "config_hash": state.get("config_hash") or (strategy.get("config_hash") if has_strategy else None),
        "source": str(source),
    }


def _portfolio_rows(report: Mapping, strategy: Mapping) -> list[dict]:
    portfolios = strategy.get("portfolios") if isinstance(strategy.get("portfolios"), Mapping) else None
    rows: list[dict] = []
    if isinstance(portfolios, Mapping) and portfolios:
        for name, item in sorted(portfolios.items()):
            if not isinstance(item, Mapping):
                continue
            rows.append({"portfolio": str(name), **dict(item)})
        return rows
    # Legacy/report fallback: expose the shared report-level book once.
    state = report.get("state") if isinstance(report.get("state"), Mapping) else {}
    engine = strategy.get("engine") if isinstance(strategy.get("engine"), Mapping) else {}
    performance = strategy.get("performance") if isinstance(strategy.get("performance"), Mapping) else {}
    rows.append({
        "portfolio": "shared",
        "settings": {},
        "starting_capital_paise": _int(report.get("starting_cash")),
        "cash_paise": _int(state.get("cash")),
        "realized_pnl_paise": _int(state.get("realized")),
        "fees_paid_paise": _int(state.get("fees")),
        "equity_paise": _int(report.get("equity")),
        "peak_equity_paise": _int(report.get("starting_cash")),
        "max_drawdown_paise": 0,
        "unrealized_pnl_paise": None,
        "open_positions": len(state.get("positions") or {}) if isinstance(state.get("positions"), Mapping) else 0,
        "closed_trades": [],
        "equity_curve": [],
        "status": engine,
        "performance": performance,
        "analytics": strategy.get("analytics") if isinstance(strategy.get("analytics"), Mapping) else {},
    })
    return rows


def trade_key(session_id: str, trade: Mapping) -> str:
    """Stable dedupe/public identifier for one closed round trip."""
    key_source = {
        "session_id": session_id,
        "portfolio": trade.get("portfolio"),
        "strategy": trade.get("strategy"),
        "symbol": trade.get("symbol"),
        "entry_date": _iso(trade.get("entry_date")),
        "exit_date": _iso(trade.get("exit_date")),
        "entry_price_paise": _int(trade.get("entry_price_paise")),
        "exit_price_paise": _int(trade.get("exit_price_paise")),
        "quantity": _int(trade.get("quantity")),
        "exit_reason": trade.get("exit_reason"),
        "entry_at": _utc_iso(trade.get("entry_at")),
        "exit_at": _utc_iso(trade.get("exit_at")),
    }
    return _sha(key_source)[:40]


def _closed_trades(report: Mapping, strategy: Mapping, portfolios: list[dict]) -> list[dict]:
    rows: list[dict] = []
    for item in portfolios:
        name = str(item.get("portfolio") or item.get("strategy") or "shared")
        trades = item.get("closed_trades")
        if not isinstance(trades, (list, tuple)):
            continue
        for trade in trades:
            if isinstance(trade, Mapping):
                row = dict(trade)
            else:
                row = {
                    "symbol": getattr(trade, "symbol", ""),
                    "token": getattr(trade, "token", ""),
                    "strategy": getattr(trade, "strategy", name),
                    "side": getattr(trade, "side", "BUY"),
                    "quantity": getattr(trade, "quantity", 0),
                    "entry_price_paise": getattr(trade, "entry_price_paise", 0),
                    "exit_price_paise": getattr(trade, "exit_price_paise", 0),
                    "entry_date": getattr(trade, "entry_date", None),
                    "exit_date": getattr(trade, "exit_date", None),
                    "entry_fee_paise": getattr(trade, "entry_fee_paise", 0),
                    "exit_fee_paise": getattr(trade, "exit_fee_paise", 0),
                    "gross_pnl_paise": getattr(trade, "gross_pnl_paise", 0),
                    "exit_reason": getattr(trade, "exit_reason", ""),
                    "signal_confidence": getattr(trade, "signal_confidence", 0.0),
                    "entry_at": getattr(trade, "entry_at", None),
                    "exit_at": getattr(trade, "exit_at", None),
                    "planned_risk_paise": getattr(trade, "planned_risk_paise", None),
                }
            entry_fee = _int(row.get("entry_fee_paise"))
            exit_fee = _int(row.get("exit_fee_paise"))
            gross = _int(row.get("gross_pnl_paise"))
            net = row.get("net_pnl_paise")
            net_paise = _int(net) if net is not None else gross - entry_fee - exit_fee
            rows.append({
                "portfolio": name,
                "strategy": str(row.get("strategy") or name),
                "symbol": str(row.get("symbol") or ""),
                "token": str(row.get("token") or "") or None,
                "side": str(row.get("side") or "BUY"),
                "quantity": _int(row.get("quantity")),
                "entry_price_paise": _int(row.get("entry_price_paise")),
                "exit_price_paise": _int(row.get("exit_price_paise")),
                "entry_date": _iso(row.get("entry_date")),
                "exit_date": _iso(row.get("exit_date")),
                "entry_fee_paise": entry_fee,
                "exit_fee_paise": exit_fee,
                "gross_pnl_paise": gross,
                "net_pnl_paise": net_paise,
                "exit_reason": str(row.get("exit_reason") or ""),
                "signal_confidence": float(row.get("signal_confidence") or 0.0),
                "entry_at": _utc_iso(row.get("entry_at")),
                "exit_at": _utc_iso(row.get("exit_at")),
                "planned_risk_paise": row.get("planned_risk_paise"),
            })
    return rows


class ResearchJournal:
    """Append/update-only SQLite store for simulated PAPER research."""

    def __init__(self, path=DEFAULT_RESEARCH_DB):
        self.path = Path(path)

    @contextmanager
    def connect(self, *, read_only: bool = False):
        if read_only:
            connection = sqlite3.connect(
                self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5
            )
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(self.path, timeout=5)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        try:
            if not read_only:
                self.ensure_schema(connection)
            yield connection
            if not read_only:
                connection.commit()
        except Exception:
            if not read_only:
                connection.rollback()
            raise
        finally:
            connection.close()

    def ensure_schema(self, connection=None) -> None:
        if connection is None:
            with self.connect() as db:
                return
        for statement in SCHEMA.split(";"):
            if statement.strip():
                connection.execute(statement)
        if "planned_risk_paise" not in {row[1] for row in connection.execute("PRAGMA table_info(research_trades)")}:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                columns = {row[1] for row in connection.execute("PRAGMA table_info(research_trades)")}
                if "planned_risk_paise" not in columns:
                    connection.execute("ALTER TABLE research_trades ADD COLUMN planned_risk_paise INTEGER")

    # ----------------------------------------------------------- writes
    def record_report(
        self,
        report: Mapping,
        *,
        session_id: Optional[str] = None,
        recorded_at: Optional[str] = None,
        source: str = "paper_controller",
        report_path: Optional[str] = None,
        provenance: Optional[Mapping] = None,
    ) -> dict:
        if not isinstance(report, Mapping):
            raise ValueError("Research report must be a mapping")
        report_hash = _sha(report)
        stamp = recorded_at or _utc_now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            seen = db.execute(
                "SELECT session_id FROM research_reports_seen WHERE report_sha256 = ?",
                (report_hash,),
            ).fetchone()
            if seen is not None:
                return {
                    "session_id": seen["session_id"],
                    "report_sha256": report_hash,
                    "deduplicated": True,
                    "recorded_at": stamp,
                }
            session_id = session_id or f"report-{report_hash[:24]}"
            meta = classify_report(report, source=source)
            strategy = report.get("strategy") if isinstance(report.get("strategy"), Mapping) else {}
            report_json = _json(report)
            extra_provenance = {
                "report_path": str(report_path) if report_path else None,
                "source": source,
                **(dict(provenance) if isinstance(provenance, Mapping) else {}),
            }
            existing = db.execute(
                "SELECT session_id, first_recorded_at FROM research_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if existing is None:
                db.execute(
                    """INSERT INTO research_sessions
                    (session_id, first_recorded_at, last_recorded_at, last_report_sha256,
                     source, classification, data_label, evaluation_mode, signal_mode,
                     session_date, signal_date, outcome_status, outcome_detail,
                     completion_status, config_hash, is_synthetic, is_live_paper,
                     is_incomplete, strategies_json, provenance_json, report_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        session_id, stamp, stamp, report_hash,
                        meta["source"], meta["classification"], meta["data_label"],
                        meta["evaluation_mode"], meta["signal_mode"],
                        meta["session_date"], meta["signal_date"], meta["outcome_status"],
                        meta["outcome_detail"], meta["completion_status"],
                        meta["config_hash"], meta["is_synthetic"], meta["is_live_paper"],
                        meta["is_incomplete"], _json(meta["strategies"], []),
                        _json(extra_provenance, {}), report_json,
                    ),
                )
            else:
                db.execute(
                    """UPDATE research_sessions SET
                       last_recorded_at = ?, last_report_sha256 = ?, source = ?,
                       classification = ?, data_label = ?, evaluation_mode = ?,
                       signal_mode = ?, session_date = ?, signal_date = ?,
                       outcome_status = ?, outcome_detail = ?, completion_status = ?,
                       config_hash = ?, is_synthetic = ?, is_live_paper = ?,
                       is_incomplete = ?, strategies_json = ?, provenance_json = ?,
                       report_json = ?
                       WHERE session_id = ?""",
                    (
                        stamp, report_hash, meta["source"], meta["classification"],
                        meta["data_label"], meta["evaluation_mode"], meta["signal_mode"],
                        meta["session_date"], meta["signal_date"], meta["outcome_status"],
                        meta["outcome_detail"], meta["completion_status"],
                        meta["config_hash"], meta["is_synthetic"], meta["is_live_paper"],
                        meta["is_incomplete"], _json(meta["strategies"], []),
                        _json(extra_provenance, {}), report_json, session_id,
                    ),
                )
            db.execute(
                "INSERT OR IGNORE INTO research_reports_seen (report_sha256, session_id, recorded_at) VALUES (?, ?, ?)",
                (report_hash, session_id, stamp),
            )

            portfolios = _portfolio_rows(report, strategy)
            for item in portfolios:
                name = str(item.get("portfolio") or "shared")
                analytics = item.get("analytics") if isinstance(item.get("analytics"), Mapping) else {}
                status = item.get("status") if isinstance(item.get("status"), Mapping) else {}
                performance = item.get("performance") if isinstance(item.get("performance"), Mapping) else {}
                settings = item.get("settings") if isinstance(item.get("settings"), Mapping) else {}
                db.execute(
                    """INSERT INTO research_portfolios
                    (session_id, strategy, portfolio_label, starting_capital_paise, cash_paise,
                     realized_pnl_paise, fees_paid_paise, equity_paise, peak_equity_paise,
                     max_drawdown_paise, unrealized_pnl_paise, open_positions, closed_trades,
                     settings_json, engine_status_json, performance_json, analytics_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(session_id, strategy) DO UPDATE SET
                     portfolio_label=excluded.portfolio_label,
                     starting_capital_paise=excluded.starting_capital_paise,
                     cash_paise=excluded.cash_paise,
                     realized_pnl_paise=excluded.realized_pnl_paise,
                     fees_paid_paise=excluded.fees_paid_paise,
                     equity_paise=excluded.equity_paise,
                     peak_equity_paise=excluded.peak_equity_paise,
                     max_drawdown_paise=excluded.max_drawdown_paise,
                     unrealized_pnl_paise=excluded.unrealized_pnl_paise,
                     open_positions=excluded.open_positions,
                     closed_trades=excluded.closed_trades,
                     settings_json=excluded.settings_json,
                     engine_status_json=excluded.engine_status_json,
                     performance_json=excluded.performance_json,
                     analytics_json=excluded.analytics_json,
                     updated_at=excluded.updated_at""",
                    (
                        session_id, name, name,
                        _int(item.get("starting_capital_paise")),
                        _int(item.get("cash_paise")),
                        _int(item.get("realized_pnl_paise")),
                        _int(item.get("fees_paid_paise")),
                        _int(item.get("equity_paise")),
                        _int(item.get("peak_equity_paise")),
                        _int(item.get("max_drawdown_paise")),
                        (
                            _int(item.get("unrealized_pnl_paise"))
                            if item.get("unrealized_pnl_paise") is not None else None
                        ),
                        _int(item.get("open_positions")),
                        len(item.get("closed_trades") or []) if isinstance(item.get("closed_trades"), (list, tuple)) else _int(item.get("closed_trades")),
                        _json(settings, {}), _json(status, {}),
                        _json(performance, {}), _json(analytics, {}), stamp,
                    ),
                )
                curve = item.get("equity_curve")
                if isinstance(curve, (list, tuple)):
                    for point in curve:
                        if not isinstance(point, Mapping):
                            continue
                        at = _iso(point.get("at"))
                        if not at or point.get("value") is None:
                            continue
                        db.execute(
                            """INSERT INTO research_equity (session_id, portfolio, at, equity_paise)
                               VALUES (?, ?, ?, ?)
                               ON CONFLICT(session_id, portfolio, at) DO UPDATE SET
                               equity_paise=excluded.equity_paise
                               WHERE research_equity.equity_paise IS NOT excluded.equity_paise""",
                            (session_id, name, at, _int(point.get("value"))),
                        )

            # Legacy/top-level curve for reports without portfolio curves.
            curve = report.get("curve")
            if isinstance(curve, (list, tuple)) and not any(
                isinstance(item.get("equity_curve"), (list, tuple)) and item.get("equity_curve")
                for item in portfolios
            ):
                for point in curve:
                    if not isinstance(point, Mapping):
                        continue
                    at = _iso(point.get("at"))
                    if not at:
                        continue
                    db.execute(
                        """INSERT INTO research_equity
                        (session_id, portfolio, at, equity_paise) VALUES (?, ?, ?, ?)
                        ON CONFLICT(session_id, portfolio, at) DO UPDATE SET
                        equity_paise=excluded.equity_paise
                        WHERE research_equity.equity_paise IS NOT excluded.equity_paise""",
                        (session_id, "shared", at, _int(point.get("value"))),
                    )

            for trade in _closed_trades(report, strategy, portfolios):
                key = trade_key(session_id, trade)
                db.execute(
                    """INSERT OR IGNORE INTO research_trades
                    (trade_key, session_id, portfolio, strategy, symbol, token, side,
                     quantity, entry_price_paise, exit_price_paise, entry_date, exit_date,
                     entry_fee_paise, exit_fee_paise, gross_pnl_paise, net_pnl_paise,
                     exit_reason, signal_confidence, entry_at, exit_at, planned_risk_paise)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        key, session_id, trade["portfolio"], trade["strategy"],
                        trade["symbol"], trade["token"], trade["side"], trade["quantity"],
                        trade["entry_price_paise"], trade["exit_price_paise"],
                        trade["entry_date"], trade["exit_date"],
                        trade["entry_fee_paise"], trade["exit_fee_paise"],
                        trade["gross_pnl_paise"], trade["net_pnl_paise"],
                        trade["exit_reason"], trade["signal_confidence"],
                        trade["entry_at"], trade["exit_at"], trade["planned_risk_paise"],
                    ),
                )

            fills = report.get("fills") if isinstance(report.get("fills"), (list, tuple)) else []
            for fill in fills:
                if not isinstance(fill, Mapping):
                    continue
                portfolio = str(fill.get("portfolio") or fill.get("strategy") or "shared")
                strategy_name = str(fill.get("strategy") or portfolio)
                symbol = str(fill.get("symbol") or "")
                side = str(fill.get("side") or "")
                at = _iso(fill.get("at")) or ""
                key = _sha({
                    "session_id": session_id, "portfolio": portfolio, "symbol": symbol,
                    "side": side, "qty": _int(fill.get("qty")), "price": _int(fill.get("price")),
                    "at": at, "reason": fill.get("reason"),
                })[:40]
                db.execute(
                    """INSERT OR IGNORE INTO research_fills
                    (fill_key, session_id, portfolio, strategy, symbol, side, quantity,
                     price_paise, fee_paise, pnl_paise, at, reason, exit_reason)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        key, session_id, portfolio, strategy_name, symbol, side,
                        _int(fill.get("qty")), _int(fill.get("price")),
                        _int(fill.get("fee")), _int(fill.get("pnl")), at,
                        str(fill.get("reason") or ""),
                        str(fill.get("exit_reason") or "") or None,
                    ),
                )

            scan = strategy.get("scan") if isinstance(strategy.get("scan"), Mapping) else {}
            observed_at = _iso(scan.get("observed_at")) or _iso(scan.get("as_of")) or stamp
            for candidate in scan.get("candidates") or []:
                if not isinstance(candidate, Mapping):
                    continue
                symbol = str(candidate.get("symbol") or "")
                token = str(candidate.get("token") or "") or None
                rank = _int(candidate.get("rank")) if candidate.get("rank") is not None else None
                score = float(candidate.get("score")) if candidate.get("score") is not None else None
                if candidate.get("rejection_reason"):
                    reason = str(candidate.get("rejection_reason"))
                    key = _sha({
                        "session_id": session_id, "category": "signal", "symbol": symbol,
                        "reason": reason,
                    })[:40]
                    db.execute(
                        """INSERT OR IGNORE INTO research_rejections
                        (rejection_key, session_id, strategy, symbol, category, reason, recorded_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (key, session_id, None, symbol or None, "signal", reason, observed_at),
                    )
                for failure in candidate.get("failures") or []:
                    reason = str(failure)
                    key = _sha({
                        "session_id": session_id, "category": "signal_failure",
                        "symbol": symbol, "reason": reason,
                    })[:40]
                    db.execute(
                        """INSERT OR IGNORE INTO research_rejections
                        (rejection_key, session_id, strategy, symbol, category, reason, recorded_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (key, session_id, None, symbol or None, "signal_failure", reason, observed_at),
                    )
                for sig in candidate.get("signals") or []:
                    if not isinstance(sig, Mapping):
                        continue
                    strategy_name = str(sig.get("strategy") or "unknown")
                    side = str(sig.get("side") or "HOLD").upper()
                    reason = str(sig.get("reason") or "")
                    entry = sig.get("entry_inr")
                    stop = sig.get("stop_inr")
                    target = sig.get("target_inr")
                    signal_key = _sha({
                        "session_id": session_id, "symbol": symbol, "token": token,
                        "strategy": strategy_name, "side": side,
                        "entry": entry, "stop": stop, "target": target,
                        "reason": reason, "as_of": sig.get("as_of"),
                    })[:40]
                    db.execute(
                        """INSERT OR IGNORE INTO research_signals
                        (signal_key, session_id, strategy, symbol, token, side, confidence,
                         entry_paise, stop_paise, target_paise, reason, as_of, observed_at,
                         data_source, selection_rank, selection_score)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            signal_key, session_id, strategy_name, symbol, token, side,
                            float(sig.get("confidence") or 0.0),
                            _int(round(float(entry) * 100)) if entry is not None else None,
                            _int(round(float(stop) * 100)) if stop is not None else None,
                            _int(round(float(target) * 100)) if target is not None else None,
                            reason, _iso(sig.get("as_of")), observed_at,
                            candidate.get("data_source"), rank, score,
                        ),
                    )

            for item in scan.get("rejected_sample") or []:
                if not isinstance(item, Mapping):
                    continue
                symbol = item.get("symbol")
                reason = str(item.get("reason") or "Screened out")
                key = _sha({
                    "session_id": session_id, "category": "scan",
                    "symbol": symbol, "reason": reason,
                })[:40]
                db.execute(
                    """INSERT OR IGNORE INTO research_rejections
                    (rejection_key, session_id, strategy, symbol, category, reason, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (key, session_id, None, str(symbol) if symbol else None, "scan", reason, observed_at),
                )

            for rejection in strategy.get("rejections") or []:
                text = str(rejection)
                strategy_name = None
                symbol = None
                reason = text
                parts = text.split(" ", 3)
                if len(parts) == 4 and parts[2] in ("BUY", "SELL", "BUY:", "SELL:"):
                    symbol, strategy_name = parts[0], parts[1]
                    reason = parts[3]
                elif len(parts) == 3 and parts[2].endswith(":"):
                    symbol, strategy_name = parts[0], parts[1]
                    reason = parts[2].rstrip(":")
                key = _sha({
                    "session_id": session_id, "category": "execution",
                    "strategy": strategy_name, "symbol": symbol, "reason": reason,
                })[:40]
                db.execute(
                    """INSERT OR IGNORE INTO research_rejections
                    (rejection_key, session_id, strategy, symbol, category, reason, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (key, session_id, strategy_name, symbol, "execution", reason, stamp),
                )

            verification = strategy.get("verification")
            if isinstance(verification, Mapping):
                market = verification.get("market_data")
                symbols = market.get("symbols") if isinstance(market, Mapping) else {}
                if isinstance(symbols, Mapping):
                    for symbol, item in symbols.items():
                        if not isinstance(item, Mapping):
                            continue
                        db.execute(
                            """INSERT OR REPLACE INTO research_market_data
                            (session_id, symbol, source, observed_at, bar_count, first_bar_at,
                             last_bar_at, skipped_rows, rejected_provider_bars, cache_written,
                             holdout_touched, rejection_reason, error)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (
                                session_id, str(symbol), item.get("source"),
                                _iso(item.get("observed_at")),
                                _int(item.get("bar_count")) if item.get("bar_count") is not None else None,
                                _iso(item.get("first_bar_at")), _iso(item.get("last_bar_at")),
                                _int(item.get("skipped_rows")) if item.get("skipped_rows") is not None else None,
                                _int(item.get("rejected_provider_bars")) if item.get("rejected_provider_bars") is not None else None,
                                int(bool(item.get("cache_written"))),
                                int(bool(item.get("holdout_touched"))),
                                item.get("rejection_reason"), item.get("error"),
                            ),
                        )
                        if item.get("rejection_reason") or item.get("error"):
                            reason = str(item.get("error") or item.get("rejection_reason"))
                            key = _sha({
                                "session_id": session_id, "category": "market_data",
                                "symbol": symbol, "reason": reason,
                            })[:40]
                            db.execute(
                                """INSERT OR IGNORE INTO research_rejections
                                (rejection_key, session_id, strategy, symbol, category, reason, recorded_at)
                                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                                (key, session_id, None, str(symbol), "market_data", reason, stamp),
                            )
            if scan and not isinstance(verification, Mapping):
                for candidate in scan.get("candidates") or []:
                    if not isinstance(candidate, Mapping):
                        continue
                    symbol = candidate.get("symbol")
                    provenance = candidate.get("provenance") if isinstance(candidate.get("provenance"), Mapping) else {}
                    if not symbol:
                        continue
                    db.execute(
                        """INSERT OR REPLACE INTO research_market_data
                        (session_id, symbol, source, observed_at, bar_count, first_bar_at,
                         last_bar_at, skipped_rows, rejected_provider_bars, cache_written,
                         holdout_touched, rejection_reason, error)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            session_id, str(symbol), candidate.get("data_source"),
                            stamp,
                            _int(candidate.get("candle_count")) if candidate.get("candle_count") is not None else None,
                            _iso(provenance.get("first_bar_at")), _iso(provenance.get("last_bar_at")),
                            _int(provenance.get("skipped_rows")) if provenance.get("skipped_rows") is not None else None,
                            _int(provenance.get("rejected_provider_bars")) if provenance.get("rejected_provider_bars") is not None else None,
                            int(bool(provenance.get("cache_written", False))),
                            int(bool(provenance.get("holdout_touched", False))),
                            candidate.get("rejection_reason"), provenance.get("error"),
                        ),
                    )
            return {
                "session_id": session_id,
                "report_sha256": report_hash,
                "deduplicated": False,
                "recorded_at": stamp,
                "classification": meta["classification"],
                "completion_status": meta["completion_status"],
            }

    # ----------------------------------------------------------- reads
    @staticmethod
    def _session_row(row, *, include_report: bool = False) -> dict:
        data = {
            "session_id": row["session_id"],
            "recorded_at": row["last_recorded_at"],
            "first_recorded_at": row["first_recorded_at"],
            "report_sha256": row["last_report_sha256"],
            "source": row["source"],
            "classification": row["classification"],
            "data_label": row["data_label"],
            "evaluation_mode": row["evaluation_mode"],
            "signal_mode": row["signal_mode"],
            "session_date": row["session_date"],
            "signal_date": row["signal_date"],
            "outcome_status": row["outcome_status"],
            "outcome_detail": row["outcome_detail"],
            "completion_status": row["completion_status"],
            "is_complete": bool(row["completion_status"] == "complete"),
            "config_hash": row["config_hash"],
            "is_synthetic": bool(row["is_synthetic"]),
            "is_live_paper": bool(row["is_live_paper"]),
            "is_incomplete": bool(row["is_incomplete"]),
            "strategies": _loads(row["strategies_json"], []),
            "provenance": _loads(row["provenance_json"], {}),
        }
        if include_report:
            data["report"] = _loads(row["report_json"], {})
        return data

    @staticmethod
    def _portfolio_row(row) -> dict:
        return {
            "session_id": row["session_id"],
            "strategy": row["strategy"],
            "portfolio": row["strategy"],
            "starting_capital_paise": row["starting_capital_paise"],
            "starting_capital_inr": round(row["starting_capital_paise"] / 100.0, 2),
            "cash_paise": row["cash_paise"],
            "cash_inr": round(row["cash_paise"] / 100.0, 2),
            "realized_pnl_paise": row["realized_pnl_paise"],
            "realized_pnl_inr": round(row["realized_pnl_paise"] / 100.0, 2),
            "fees_paid_paise": row["fees_paid_paise"],
            "fees_paid_inr": round(row["fees_paid_paise"] / 100.0, 2),
            "equity_paise": row["equity_paise"],
            "equity_inr": round(row["equity_paise"] / 100.0, 2),
            "peak_equity_paise": row["peak_equity_paise"],
            "max_drawdown_paise": row["max_drawdown_paise"],
            "unrealized_pnl_paise": row["unrealized_pnl_paise"],
            "open_positions": row["open_positions"],
            "closed_trades": row["closed_trades"],
            "settings": _loads(row["settings_json"], {}),
            "engine": _loads(row["engine_status_json"], {}),
            "performance": _loads(row["performance_json"], {}),
            "analytics": _loads(row["analytics_json"], {}),
            "updated_at": row["updated_at"],
        }

    def list_sessions(
        self,
        *,
        limit: int = 100,
        classification: Optional[str] = None,
        completion_status: Optional[str] = None,
        is_live_paper: Optional[bool] = None,
    ) -> list[dict]:
        if not self.path.is_file():
            return []
        query = "SELECT * FROM research_sessions"
        clauses: list[str] = []
        params: list = []
        if classification:
            clauses.append("classification = ?")
            params.append(classification)
        if completion_status:
            clauses.append("completion_status = ?")
            params.append(completion_status)
        if is_live_paper is not None:
            clauses.append("is_live_paper = ?")
            params.append(int(bool(is_live_paper)))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY last_recorded_at DESC, session_id DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        with self.connect(read_only=True) as db:
            return [self._session_row(row) for row in db.execute(query, params)]

    def _resolve_session(self, db, session_id: Optional[str]) -> Optional[str]:
        if session_id:
            row = db.execute(
                "SELECT session_id FROM research_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            return row["session_id"] if row else None
        row = db.execute(
            "SELECT session_id FROM research_sessions ORDER BY last_recorded_at DESC, session_id DESC LIMIT 1"
        ).fetchone()
        return row["session_id"] if row else None

    def get_report(self, session_id: Optional[str] = None) -> Optional[dict]:
        if not self.path.is_file():
            return None
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return None
            row = db.execute(
                "SELECT report_json FROM research_sessions WHERE session_id = ?",
                (resolved,),
            ).fetchone()
            return _loads(row["report_json"], {}) if row else None

    def entry_shadow_sessions(self, session_id: Optional[str] = None) -> tuple:
        """Read one versioned evidence cohort in a single SQLite snapshot."""
        if not self.path.is_file():
            return None, None, []
        with self.connect(read_only=True) as db:
            db.execute("BEGIN")
            resolved = self._resolve_session(db, session_id)
            selected = db.execute(
                """SELECT classification, evaluation_mode, signal_mode
                   FROM research_sessions WHERE session_id = ?""",
                (resolved,),
            ).fetchone()
            if selected is None:
                return None, None, []
            path = "$.strategy.entry_validation_shadow"
            rows = db.execute(
                """SELECT session_id, session_date, json_extract(report_json, ?) AS snapshot
                   FROM research_sessions
                   WHERE classification IS ? AND evaluation_mode IS ? AND signal_mode IS ?
                     AND json_extract(report_json, ?) = 1 AND session_date IS NOT NULL
                   ORDER BY session_date, session_id""",
                (path, *tuple(selected), f"{path}.version"),
            )
            return resolved, dict(selected), [
                {**dict(row), "snapshot": _loads(row["snapshot"], {})} for row in rows
            ]

    def list_portfolios(self, session_id: Optional[str] = None) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return []
            rows = db.execute(
                "SELECT * FROM research_portfolios WHERE session_id = ? ORDER BY strategy",
                (resolved,),
            ).fetchall()
            return [self._portfolio_row(row) for row in rows]

    def list_trades(
        self,
        session_id: Optional[str] = None,
        *,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        exit_reason: Optional[str] = None,
        limit: int = 500,
    ) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return []
            query = "SELECT * FROM research_trades WHERE session_id = ?"
            params: list = [resolved]
            if strategy:
                query += " AND strategy = ?"
                params.append(strategy)
            if symbol:
                query += " AND symbol = ?"
                params.append(symbol)
            if exit_reason:
                query += " AND exit_reason = ?"
                params.append(exit_reason)
            query += " ORDER BY exit_date, exit_at, trade_key LIMIT ?"
            params.append(max(1, min(int(limit), 5000)))
            rows = db.execute(query, params).fetchall()
            return [self._trade_row(row) for row in rows]

    @staticmethod
    def _trade_row(row) -> dict:
        item = dict(row)
        item["net_pnl_inr"] = round(row["net_pnl_paise"] / 100.0, 2)
        item["gross_pnl_inr"] = round(row["gross_pnl_paise"] / 100.0, 2)
        item["fees_inr"] = round(
            (row["entry_fee_paise"] + row["exit_fee_paise"]) / 100.0, 2
        )
        item["entry_price_inr"] = round(row["entry_price_paise"] / 100.0, 2)
        item["exit_price_inr"] = round(row["exit_price_paise"] / 100.0, 2)
        return item

    def get_trade(
        self, trade_key_value: str, *, session_id: Optional[str] = None
    ) -> Optional[dict]:
        if not self.path.is_file():
            return None
        with self.connect(read_only=True) as db:
            if session_id:
                resolved = self._resolve_session(db, session_id)
                if resolved is None:
                    return None
                row = db.execute(
                    "SELECT * FROM research_trades WHERE trade_key = ? AND session_id = ?",
                    (trade_key_value, resolved),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM research_trades WHERE trade_key = ?",
                    (trade_key_value,),
                ).fetchone()
            return self._trade_row(row) if row else None

    def list_fills(
        self,
        session_id: Optional[str] = None,
        *,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        limit: int = 1000,
    ) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return []
            query = "SELECT * FROM research_fills WHERE session_id = ?"
            params: list = [resolved]
            if strategy:
                query += " AND strategy = ?"
                params.append(strategy)
            if symbol:
                query += " AND symbol = ?"
                params.append(symbol)
            query += " ORDER BY at, fill_key LIMIT ?"
            params.append(max(1, min(int(limit), 5000)))
            return [dict(row) for row in db.execute(query, params).fetchall()]

    def list_signals(
        self,
        session_id: Optional[str] = None,
        *,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        side: Optional[str] = None,
        limit: int = 1000,
    ) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return []
            query = "SELECT * FROM research_signals WHERE session_id = ?"
            params: list = [resolved]
            if strategy:
                query += " AND strategy = ?"
                params.append(strategy)
            if symbol:
                query += " AND symbol = ?"
                params.append(symbol)
            if side:
                query += " AND side = ?"
                params.append(side.upper())
            query += " ORDER BY observed_at, symbol, strategy LIMIT ?"
            params.append(max(1, min(int(limit), 5000)))
            return [dict(row) for row in db.execute(query, params).fetchall()]

    def list_rejections(
        self,
        session_id: Optional[str] = None,
        *,
        category: Optional[str] = None,
        strategy: Optional[str] = None,
        symbol: Optional[str] = None,
        limit: int = 1000,
    ) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return []
            query = "SELECT * FROM research_rejections WHERE session_id = ?"
            params: list = [resolved]
            if category:
                query += " AND category = ?"
                params.append(category)
            if strategy:
                query += " AND strategy = ?"
                params.append(strategy)
            if symbol:
                query += " AND symbol = ?"
                params.append(symbol)
            query += " ORDER BY category, recorded_at, rejection_key LIMIT ?"
            params.append(max(1, min(int(limit), 5000)))
            return [dict(row) for row in db.execute(query, params).fetchall()]

    def rejection_summary(self, session_id: Optional[str] = None) -> dict:
        if not self.path.is_file():
            return {"total": 0, "by_category": {}, "by_strategy": {}, "top_reasons": []}
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return {"total": 0, "by_category": {}, "by_strategy": {}, "top_reasons": []}
            rows = db.execute(
                "SELECT category, strategy, reason FROM research_rejections WHERE session_id = ?",
                (resolved,),
            ).fetchall()
            by_category: dict[str, int] = {}
            by_strategy: dict[str, int] = {}
            reasons: dict[str, int] = {}
            for row in rows:
                category = row["category"] or "unknown"
                by_category[category] = by_category.get(category, 0) + 1
                strategy_name = row["strategy"] or "unattributed"
                by_strategy[strategy_name] = by_strategy.get(strategy_name, 0) + 1
                reason = row["reason"] or "unspecified"
                reasons[reason] = reasons.get(reason, 0) + 1
            top = sorted(reasons.items(), key=lambda item: (-item[1], item[0]))[:20]
            return {
                "total": len(rows),
                "by_category": dict(sorted(by_category.items())),
                "by_strategy": dict(sorted(by_strategy.items())),
                "top_reasons": [
                    {"reason": reason, "count": count} for reason, count in top
                ],
            }

    def equity_history(self, session_id: Optional[str] = None) -> dict:
        if not self.path.is_file():
            return {"session_id": session_id, "portfolios": {}}
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return {"session_id": None, "portfolios": {}}
            rows = db.execute(
                "SELECT portfolio, at, equity_paise FROM research_equity WHERE session_id = ? ORDER BY at",
                (resolved,),
            ).fetchall()
            portfolios: dict[str, list[dict]] = {}
            for row in rows:
                portfolios.setdefault(row["portfolio"], []).append({
                    "at": row["at"],
                    "equity_paise": row["equity_paise"],
                    "equity_inr": round(row["equity_paise"] / 100.0, 2),
                })
            return {"session_id": resolved, "portfolios": portfolios}

    def market_data_health(self, session_id: Optional[str] = None) -> dict:
        if not self.path.is_file():
            return {
                "session_id": None, "symbols": [], "counts": {
                    "symbols": 0, "with_bars": 0, "with_errors": 0,
                    "cache_written": False, "holdout_touched": False,
                },
            }
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return {
                    "session_id": None, "symbols": [], "counts": {
                        "symbols": 0, "with_bars": 0, "with_errors": 0,
                        "cache_written": False, "holdout_touched": False,
                    },
                }
            session = db.execute(
                "SELECT * FROM research_sessions WHERE session_id = ?", (resolved,)
            ).fetchone()
            rows = db.execute(
                "SELECT * FROM research_market_data WHERE session_id = ? ORDER BY symbol",
                (resolved,),
            ).fetchall()
            symbols = [{
                "symbol": row["symbol"],
                "source": row["source"],
                "observed_at": row["observed_at"],
                "bar_count": row["bar_count"],
                "first_bar_at": row["first_bar_at"],
                "last_bar_at": row["last_bar_at"],
                "skipped_rows": row["skipped_rows"],
                "rejected_provider_bars": row["rejected_provider_bars"],
                "cache_written": bool(row["cache_written"]),
                "holdout_touched": bool(row["holdout_touched"]),
                "rejection_reason": row["rejection_reason"],
                "error": row["error"],
            } for row in rows]
            report = _loads(session["report_json"], {}) if session else {}
            strategy = report.get("strategy") if isinstance(report.get("strategy"), Mapping) else {}
            return {
                "session_id": resolved,
                "signal_mode": session["signal_mode"] if session else None,
                "evaluation_mode": session["evaluation_mode"] if session else None,
                "data_source": strategy.get("data_source"),
                "quote_source": strategy.get("quote_source"),
                "scan_error": strategy.get("scan_error"),
                "symbols": symbols,
                "counts": {
                    "symbols": len(symbols),
                    "with_bars": sum(1 for row in symbols if (row["bar_count"] or 0) > 0),
                    "with_errors": sum(1 for row in symbols if row["error"] or row["rejection_reason"]),
                    "cache_written": any(row["cache_written"] for row in symbols),
                    "holdout_touched": any(row["holdout_touched"] for row in symbols),
                },
            }

    def get_session(self, session_id: Optional[str] = None, *, include_report: bool = True) -> Optional[dict]:
        if not self.path.is_file():
            return None
        with self.connect(read_only=True) as db:
            resolved = self._resolve_session(db, session_id)
            if resolved is None:
                return None
            row = db.execute(
                "SELECT * FROM research_sessions WHERE session_id = ?", (resolved,)
            ).fetchone()
            if row is None:
                return None
            result = self._session_row(row, include_report=include_report)
            result["session_id"] = resolved
            result["portfolios"] = self.list_portfolios(resolved)
            result["equity"] = self.equity_history(resolved)
            result["market_data"] = self.market_data_health(resolved)
            result["rejections_summary"] = self.rejection_summary(resolved)
            return result

    # ----------------------------------------------------------- exports
    def record_export(self, record: Mapping) -> dict:
        with self.connect() as db:
            db.execute(
                """INSERT INTO morning_report_exports
                (export_id, session_id, generated_at, session_date, classification,
                 completion_status, report_sha256, json_path, csv_path, html_path,
                 sections, formats)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(record["export_id"]), str(record["session_id"]),
                    str(record["generated_at"]), record.get("session_date"),
                    record.get("classification"), record.get("completion_status"),
                    str(record.get("report_sha256") or ""), str(record["json_path"]),
                    str(record["csv_path"]), str(record["html_path"]),
                    int(record.get("sections") or 0),
                    str(record.get("formats") or "json,csv,html"),
                ),
            )
        return dict(record)

    def list_exports(self, session_id: Optional[str] = None) -> list[dict]:
        if not self.path.is_file():
            return []
        with self.connect(read_only=True) as db:
            if session_id:
                rows = db.execute(
                    "SELECT * FROM morning_report_exports WHERE session_id = ? ORDER BY generated_at DESC, export_id DESC",
                    (session_id,),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM morning_report_exports ORDER BY generated_at DESC, export_id DESC"
                ).fetchall()
            return [dict(row) for row in rows]

    def get_export(self, export_id: str) -> Optional[dict]:
        if not self.path.is_file():
            return None
        with self.connect(read_only=True) as db:
            row = db.execute(
                "SELECT * FROM morning_report_exports WHERE export_id = ?", (export_id,)
            ).fetchone()
            return dict(row) if row else None
