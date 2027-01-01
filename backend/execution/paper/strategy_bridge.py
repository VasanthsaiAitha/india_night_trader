"""PAPER-only strategy signal bridge and simulated decision engine.

This module connects point-in-time market ranking (``market_ranking.py``),
complete-session minute-candle evaluation (``strategy.py``) and PAPER-only
order simulation. It never imports a broker SDK, never submits orders and never
fabricates candles or quotes.

Key safeguards
--------------
* Signals are evaluated only from complete cached minute sessions. Missing or
  unresolved minutes reject the symbol with an explicit reason.
* Ranking is point-in-time and computed once per scan (no repeated/look-ahead
  ranking work).
* Quotes supplied to entry/exit decisions must already be validated as fresh,
  complete and on the same Indian trading date by the live controller.
* No short selling, no leverage, no live orders. Budget, position size, risk
  per entry, daily loss and daily entry limits are enforced before fills.
* Charges are modeled with ``accounting.estimate_charges("MIS", ...)`` and
  adverse slippage is applied to both entries and exits.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from types import MappingProxyType
from typing import Mapping, Optional, Sequence

from backend.accounting.charges import estimate_charges
from backend.market_data.coverage import SOURCE as HISTORY_SOURCE, expected_bars
from backend.core.market_time import IST, MIS_BROKER_CUTOFF, MIS_ENTRY_END, NSE_CALENDAR, current_trading_date
from backend.market_data.cache import (
    Candle,
    HistoricalCache,
    SESSION_CLOSE,
    SESSION_OPEN,
    _session_bounds,
    _valid_ohlc,
)
from backend.market_data.ranking import MarketRanker, DEFAULT_CONFIG as RANKING_DEFAULT_CONFIG
from backend.strategies.registry import Signal, load_strategy, list_strategies
from backend.execution.paper.independent import validate_portfolio_overrides

logger = logging.getLogger(__name__)

UTC = timezone.utc

# Signal strategies are only allowed to enter during regular MIS hours.
ENTRY_WINDOW_START = SESSION_OPEN
ENTRY_WINDOW_END = min(MIS_ENTRY_END, time(14, 30))

DEFAULT_MAX_CONCURRENT_POSITIONS = 1
DEFAULT_MAX_DAILY_ENTRIES = 2
DEFAULT_MAX_DAILY_LOSS_INR = Decimal("50.00")
DEFAULT_MAX_POSITION_SIZE_INR = Decimal("10000.00")
DEFAULT_RISK_PER_TRADE_INR = Decimal("1000.00")
DEFAULT_SLIPPAGE_BPS = 5
DEFAULT_STRATEGIES = ("opening_range", "momentum", "vwap")
DEFAULT_SIGNAL_MODE = "historical"
SIGNAL_MODES = ("historical", "live")
DEFAULT_EVALUATION_MODE = "shared"
EVALUATION_MODES = ("shared", "independent")
MAX_LIVE_SYMBOLS = 20
DEFAULT_MAX_CANDLE_AGE_SECONDS = 180
STRATEGY_CONFIG_FIELDS = {
    "enabled", "strategies", "max_concurrent_positions", "signal_mode", "live_symbols",
    "evaluation_mode", "portfolios", "max_candle_age_seconds",
}


def _money_paise(value, label: str, *, allow_zero: bool = False) -> int:
    try:
        amount = Decimal(str(value))
    except Exception as exc:  # Decimal raises InvalidOperation
        raise ValueError(f"{label} must be a finite INR amount") from exc
    if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
        raise ValueError(f"{label} must be {'nonnegative' if allow_zero else 'positive'}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _positive_price_paise(value) -> Optional[int]:
    """Return a positive integer paise price, or None for unusable input."""
    if value is None or isinstance(value, (bool, Mapping)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    try:
        price = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return price if price > 0 else None


def _usable_quote(quote) -> Optional[tuple[int, int]]:
    """Return (bid_paise, ask_paise) for a complete uncrossed quote, else None."""
    if not isinstance(quote, Mapping):
        return None
    bid = _positive_price_paise(quote.get("bid_paise"))
    ask = _positive_price_paise(quote.get("ask_paise"))
    if bid is None or ask is None or bid > ask:
        return None
    return bid, ask


def strategy_enabled(config: Mapping[str, object]) -> bool:
    """Return True only when the optional strategy block is explicitly enabled."""
    value = config.get("strategy")
    return isinstance(value, Mapping) and value.get("enabled") is True


def resolve_signal_date(today: date, holdout_from: Optional[date] = None) -> date:
    """Latest completed NSE session eligible for point-in-time signal evaluation.

    Signals are evaluated on complete cached minute sessions. Never use today's
    partial session or any date on/after the research holdout cutoff.
    """
    if holdout_from is None:
        from backend.backtesting.window import DEFAULT_HOLDOUT_FROM as holdout_from
    cutoff = min(today - timedelta(days=1), holdout_from - timedelta(days=1))
    while not NSE_CALENDAR.is_trading_day(cutoff):
        cutoff -= timedelta(days=1)
    return cutoff


def validate_strategy_config(value) -> dict:
    """Validate the optional ``strategy`` section of a paper setup config.

    ``signal_mode`` defaults to ``historical``: signals evaluate complete
    cached minute sessions from the latest permitted completed date.
    ``live`` is an explicit prospective PAPER-validation mode evaluating
    today's live read-only minute bars without writing historical rows.

    ``evaluation_mode`` defaults to ``shared``: all strategies share one
    simulated cash/position book and its limits. ``independent`` gives each
    selected strategy its own isolated PAPER sleeve with the configured
    starting capital and risk limits, so one strategy's positions cannot
    consume another strategy's limits.
    """
    if value is None:
        return {
            "enabled": False,
            "strategies": list(DEFAULT_STRATEGIES),
            "max_concurrent_positions": DEFAULT_MAX_CONCURRENT_POSITIONS,
            "signal_mode": DEFAULT_SIGNAL_MODE,
            "evaluation_mode": DEFAULT_EVALUATION_MODE,
        }
    if not isinstance(value, dict):
        raise ValueError("strategy must be an object")
    if set(value) - STRATEGY_CONFIG_FIELDS:
        raise ValueError("strategy contains unsupported fields")
    enabled = value.get("enabled", False)
    if not isinstance(enabled, bool):
        raise ValueError("strategy.enabled must be true or false")
    strategies = value.get("strategies", list(DEFAULT_STRATEGIES))
    if not isinstance(strategies, (list, tuple)) or not strategies:
        raise ValueError("strategy.strategies must list at least one strategy")
    registered = {item["name"] for item in list_strategies()}
    cleaned = []
    for name in strategies:
        if not isinstance(name, str) or name not in registered:
            raise ValueError(f"Unknown strategy: {name!r}")
        if name in cleaned:
            raise ValueError(f"Duplicate strategy: {name}")
        cleaned.append(name)
    concurrent = value.get("max_concurrent_positions", DEFAULT_MAX_CONCURRENT_POSITIONS)
    if isinstance(concurrent, bool) or not isinstance(concurrent, int) or not 1 <= concurrent <= 100:
        raise ValueError("strategy.max_concurrent_positions must be an integer between 1 and 100")
    signal_mode = value.get("signal_mode", DEFAULT_SIGNAL_MODE)
    if signal_mode not in SIGNAL_MODES:
        raise ValueError(f"strategy.signal_mode must be one of {list(SIGNAL_MODES)}")
    evaluation_mode = value.get("evaluation_mode", DEFAULT_EVALUATION_MODE)
    if evaluation_mode not in EVALUATION_MODES:
        raise ValueError(
            f"strategy.evaluation_mode must be one of {list(EVALUATION_MODES)}"
        )
    live_symbols = value.get("live_symbols", [])
    if live_symbols is None:
        live_symbols = []
    if not isinstance(live_symbols, (list, tuple)):
        raise ValueError("strategy.live_symbols must be a list of NSE trading symbols")
    cleaned_symbols: list[str] = []
    for symbol in live_symbols:
        if not isinstance(symbol, str) or not re.fullmatch(r"[A-Z0-9&.-]+-EQ", symbol):
            raise ValueError(f"Invalid live NSE symbol: {symbol!r}")
        if symbol in cleaned_symbols:
            raise ValueError(f"Duplicate live symbol: {symbol}")
        cleaned_symbols.append(symbol)
    if len(cleaned_symbols) > MAX_LIVE_SYMBOLS:
        raise ValueError(
            f"strategy.live_symbols supports at most {MAX_LIVE_SYMBOLS} symbols"
        )
    if cleaned_symbols and signal_mode != "live":
        raise ValueError("strategy.live_symbols requires strategy.signal_mode 'live'")
    cleaned_portfolios = validate_portfolio_overrides(
        value.get("portfolios"), cleaned, evaluation_mode
    )
    cleaned_config = {
        "enabled": enabled,
        "strategies": cleaned,
        "max_concurrent_positions": concurrent,
        "signal_mode": signal_mode,
        "evaluation_mode": evaluation_mode,
    }
    if "max_candle_age_seconds" in value:
        max_candle_age = value["max_candle_age_seconds"]
        if (
            isinstance(max_candle_age, bool)
            or not isinstance(max_candle_age, int)
            or not 1 <= max_candle_age <= 3600
        ):
            raise ValueError(
                "strategy.max_candle_age_seconds must be an integer between 1 and 3600"
            )
        cleaned_config["max_candle_age_seconds"] = max_candle_age
    if cleaned_symbols:
        cleaned_config["live_symbols"] = cleaned_symbols
    if cleaned_portfolios:
        cleaned_config["portfolios"] = cleaned_portfolios
    return cleaned_config


def validate_quote_snapshot(
    raw_quotes,
    symbols: Sequence[str],
    now: datetime,
    *,
    max_quote_age_seconds: int = 60,
    max_spread_bps: Optional[int] = None,
) -> tuple[dict[str, dict], dict[str, str], list[str]]:
    """Validate a raw quote snapshot and normalize accepted quotes to paise.

    Rejects stale, future, wrong-date, malformed, duplicate, missing, crossed
    or thin-depth quotes. Returns ``(valid, reasons_by_symbol, snapshot_errors)``.
    No synthetic values are invented for missing symbols.
    """
    if now.tzinfo is None:
        raise ValueError("Quote clock must be timezone-aware")
    current = now.astimezone(IST)
    requested = [str(symbol) for symbol in symbols]
    reasons: dict[str, str] = {}
    snapshot_errors: list[str] = []
    if not isinstance(raw_quotes, list):
        for symbol in requested:
            reasons[symbol] = "Quote snapshot is not a list."
        return {}, reasons, ["Quote snapshot is not a list."]

    rows_by_symbol: dict[str, Mapping] = {}
    duplicates: set[str] = set()
    for row in raw_quotes:
        if not isinstance(row, Mapping):
            snapshot_errors.append("Quote snapshot contains a malformed row.")
            continue
        symbol = row.get("symbol")
        if symbol not in requested:
            continue
        if symbol in rows_by_symbol:
            duplicates.add(symbol)
            continue
        rows_by_symbol[symbol] = row

    valid: dict[str, dict] = {}
    for symbol in requested:
        if symbol not in rows_by_symbol:
            reasons[symbol] = "Missing quote from snapshot."
            continue
        if symbol in duplicates:
            reasons[symbol] = "Duplicate quote in snapshot."
            continue
        row = rows_by_symbol[symbol]
        try:
            stamp = row.get("timestamp")
            if not isinstance(stamp, str) or not stamp:
                raise ValueError("Quote timestamp is missing.")
            quote_time = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if quote_time.tzinfo is None:
                raise ValueError("Quote timestamp requires a UTC offset.")
            quote_day = quote_time.astimezone(IST).date()
            if quote_day != current.date():
                raise ValueError(
                    f"Quote is dated {quote_day.isoformat()}, not today's Indian trading date."
                )
            age = (current - quote_time).total_seconds()
            if age < -2 or age > max_quote_age_seconds:
                raise ValueError(
                    f"Quote is stale or in the future (age {age:.1f}s, "
                    f"limit {max_quote_age_seconds}s)."
                )
            bid = _money_paise(row.get("bid"), "bid")
            ask = _money_paise(row.get("ask"), "ask")
            if bid > ask:
                raise ValueError("Quote ask is below bid.")
            sizes: dict[str, int] = {}
            for key in ("bid_size", "ask_size"):
                value = row.get(key)
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    raise ValueError(f"{key} must be a positive integer.")
                sizes[key] = value
            spread_bps = (ask - bid) * 10000.0 / bid
            if max_spread_bps is not None and spread_bps > max_spread_bps:
                raise ValueError(
                    f"Quote spread {spread_bps:.1f} bps exceeds limit {max_spread_bps} bps."
                )
            valid[symbol] = {
                "symbol": symbol,
                "bid_paise": bid,
                "ask_paise": ask,
                "bid_size": sizes["bid_size"],
                "ask_size": sizes["ask_size"],
                "timestamp": quote_time.astimezone(UTC).isoformat(),
                "quote_time": quote_time.astimezone(UTC),
                "spread_bps": spread_bps,
            }
        except (TypeError, ValueError, InvalidOperation) as exc:
            reasons[symbol] = str(exc) or "Invalid quote."
    return valid, reasons, snapshot_errors


@dataclass
class StrategyResult:
    """One named strategy's signal for a symbol."""

    strategy: str
    signal: Signal

    def to_dict(self) -> dict:
        result = self.signal.to_dict()
        result["strategy"] = self.strategy
        return result


@dataclass
class SymbolEvaluation:
    """Complete-session or prospective live evaluation for one candidate."""

    symbol: str
    token: str
    as_of: date
    signals: list[StrategyResult]
    rejection_reason: Optional[str] = None
    entry_blocked_reason: Optional[str] = None
    failures: list[str] = field(default_factory=list)
    candle_count: int = 0
    expected_bars: int = 0
    missing_bars: int = 0
    unresolved_missing_bars: int = 0
    data_source: str = "historical_cache"
    provenance: dict = field(default_factory=dict)
    last_close_paise: Optional[int] = None


@dataclass
class SignalProposal:
    """A strategy signal translated into a concrete PAPER entry/exit proposal."""

    symbol: str
    token: str
    side: str  # "BUY" | "SELL"
    strategy: str
    confidence: float
    entry_paise: int
    stop_paise: Optional[int]
    target_paise: Optional[int]
    quantity: int
    risk_per_share_paise: Optional[int]
    estimated_entry_fee_paise: int
    estimated_exit_fee_paise: int
    reason: str
    as_of: date  # execution trading date
    timestamp: datetime
    signal_date: Optional[date] = None

    def to_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "token": self.token,
            "side": self.side,
            "strategy": self.strategy,
            "confidence": round(self.confidence, 4),
            "entry_inr": round(self.entry_paise / 100.0, 2),
            "stop_inr": round(self.stop_paise / 100.0, 2) if self.stop_paise else None,
            "target_inr": round(self.target_paise / 100.0, 2) if self.target_paise else None,
            "quantity": self.quantity,
            "risk_per_share_inr": round(self.risk_per_share_paise / 100.0, 2)
            if self.risk_per_share_paise else None,
            "estimated_entry_fee_inr": round(self.estimated_entry_fee_paise / 100.0, 2),
            "estimated_exit_fee_inr": round(self.estimated_exit_fee_paise / 100.0, 2),
            "reason": self.reason,
            "as_of": self.as_of.isoformat(),
            "signal_date": self.signal_date.isoformat() if self.signal_date else None,
            "timestamp": self.timestamp.isoformat(),
        }


@dataclass
class OpenPaperPosition:
    """An open PAPER position tracked by the decision engine."""

    symbol: str
    token: str
    side: str
    quantity: int
    entry_price_paise: int
    entry_date: date
    stop_paise: Optional[int]
    target_paise: Optional[int]
    entry_fee_paise: int
    risk_per_share_paise: Optional[int]
    strategy: str
    signal_confidence: float
    signal_reason: str
    entry_timestamp: datetime
    planned_risk_paise: Optional[int] = None

    @property
    def cost_basis_paise(self) -> int:
        return self.entry_price_paise * self.quantity + self.entry_fee_paise


@dataclass
class ClosedPaperTrade:
    """A completed PAPER round trip used for performance tracking."""

    symbol: str
    token: str
    strategy: str
    side: str
    quantity: int
    entry_price_paise: int
    exit_price_paise: int
    entry_date: date
    exit_date: date
    entry_fee_paise: int
    exit_fee_paise: int
    gross_pnl_paise: int
    exit_reason: str
    signal_confidence: float
    entry_at: Optional[datetime] = None
    exit_at: Optional[datetime] = None
    planned_risk_paise: Optional[int] = None

    @property
    def total_fees_paise(self) -> int:
        return self.entry_fee_paise + self.exit_fee_paise

    @property
    def net_pnl_paise(self) -> int:
        return self.gross_pnl_paise - self.total_fees_paise


def summarize_closed_trades(
    trades: Sequence[ClosedPaperTrade],
    *,
    as_of: date,
    open_positions: int,
    fees_paid_paise: int,
    realized_pnl_paise: int,
) -> dict:
    """Build the shared performance report shape for one or several sleeves."""
    rows = list(trades)

    def summarize(items: list[ClosedPaperTrade]) -> dict:
        total = len(items)
        winning = sum(1 for t in items if t.net_pnl_paise > 0)
        losing = sum(1 for t in items if t.net_pnl_paise < 0)
        gross = sum(t.gross_pnl_paise for t in items)
        fees = sum(t.total_fees_paise for t in items)
        net = gross - fees
        wins = [t.net_pnl_paise for t in items if t.net_pnl_paise > 0]
        losses = [t.net_pnl_paise for t in items if t.net_pnl_paise < 0]
        profit_factor = None
        if losses:
            profit_factor = round(
                (sum(wins) / abs(sum(losses))) if abs(sum(losses)) else None, 4
            ) if sum(wins) else 0.0
        return {
            "trades": total,
            "winning": winning,
            "losing": losing,
            "win_rate": round(winning / total, 4) if total else 0,
            "gross_pnl_inr": round(gross / 100.0, 2),
            "fees_inr": round(fees / 100.0, 2),
            "net_pnl_inr": round(net / 100.0, 2),
            "average_win_inr": round(sum(wins) / len(wins) / 100.0, 2) if wins else 0,
            "average_loss_inr": round(sum(losses) / len(losses) / 100.0, 2) if losses else 0,
            "profit_factor": profit_factor,
        }

    overall = summarize(rows)
    by_strategy: dict[str, list[ClosedPaperTrade]] = {}
    for trade in rows:
        by_strategy.setdefault(trade.strategy, []).append(trade)
    strategy_stats = {name: summarize(items) for name, items in sorted(by_strategy.items())}
    exit_reasons: dict[str, int] = {}
    for trade in rows:
        exit_reasons[trade.exit_reason] = exit_reasons.get(trade.exit_reason, 0) + 1
    wins = [t.net_pnl_paise for t in rows if t.net_pnl_paise > 0]
    losses = [t.net_pnl_paise for t in rows if t.net_pnl_paise < 0]
    profit_factor = None
    if losses:
        profit_factor = round(sum(wins) / abs(sum(losses)), 4) if sum(wins) else 0.0
    return {
        "as_of": as_of.isoformat(),
        "total_trades": overall["trades"],
        "winning_trades": overall["winning"],
        "losing_trades": overall["losing"],
        "win_rate": overall["win_rate"],
        "gross_pnl_inr": overall["gross_pnl_inr"],
        "fees_inr": overall["fees_inr"],
        "net_pnl_inr": overall["net_pnl_inr"],
        "average_win_inr": overall["average_win_inr"],
        "average_loss_inr": overall["average_loss_inr"],
        "profit_factor": profit_factor,
        "by_strategy": strategy_stats,
        "exit_reasons": exit_reasons,
        "open_positions": int(open_positions),
        "fees_paid_inr": round(fees_paid_paise / 100.0, 2),
        "realized_pnl_inr": round(realized_pnl_paise / 100.0, 2),
    }


class StrategySignalFeed:
    """Point-in-time ranking plus complete-session strategy evaluation."""

    def __init__(
        self,
        cache: HistoricalCache,
        instruments: Mapping[str, dict],
        strategies: Optional[Sequence[str]] = None,
        *,
        as_of: Optional[date] = None,
        lookback_days: int = 90,
        ranking_config: Optional[Mapping[str, object]] = None,
        signal_mode: str = DEFAULT_SIGNAL_MODE,
        live_candles=None,
        live_symbols: Optional[Sequence[str]] = None,
        max_candle_age_seconds: int = DEFAULT_MAX_CANDLE_AGE_SECONDS,
    ):
        if signal_mode not in SIGNAL_MODES:
            raise ValueError(f"Unknown signal mode: {signal_mode!r}")
        if signal_mode == "live" and live_candles is None:
            raise ValueError("Live signal mode requires a live candle provider.")
        if (
            isinstance(max_candle_age_seconds, bool)
            or not isinstance(max_candle_age_seconds, int)
            or not 1 <= max_candle_age_seconds <= 3600
        ):
            raise ValueError("max_candle_age_seconds must be an integer between 1 and 3600")
        self.cache = cache
        self.instruments = dict(instruments)
        self.strategies = self._validate_strategies(strategies)
        self.signal_mode = signal_mode
        self.as_of = as_of or current_trading_date()
        self.lookback_days = int(lookback_days)
        self.ranking_config = dict(RANKING_DEFAULT_CONFIG)
        if ranking_config:
            self.ranking_config.update(ranking_config)
        self.live_candles = live_candles
        self.observe_candles = None
        self.live_symbols = [str(symbol) for symbol in (live_symbols or [])]
        self.max_candle_age_seconds = max_candle_age_seconds
        self._ranker: Optional[MarketRanker] = None
        self._ranking_result = None

    @staticmethod
    def _validate_strategies(strategies: Optional[Sequence[str]]) -> list[str]:
        names = list(strategies or DEFAULT_STRATEGIES)
        registered = {item["name"] for item in list_strategies()}
        cleaned = []
        for name in names:
            if name not in registered:
                raise ValueError(f"Unknown strategy: {name!r}")
            if name not in cleaned:
                cleaned.append(name)
        if not cleaned:
            raise ValueError("At least one strategy is required")
        return cleaned

    @property
    def ranker(self) -> MarketRanker:
        if self._ranker is None:
            self._ranker = MarketRanker(
                self.cache,
                self.instruments,
                config=self.ranking_config,
                as_of=self.as_of,
                lookback_days=self.lookback_days,
            )
        return self._ranker

    def rank_once(self):
        """Return the cached point-in-time ranking result."""
        if self._ranking_result is None:
            self._ranking_result = self.ranker.rank()
        return self._ranking_result

    def get_shortlist(self, max_candidates: int = 20) -> list[dict]:
        result = self.rank_once()
        shortlist = []
        for stock in result.shortlist[:max_candidates]:
            shortlist.append({
                "symbol": stock.symbol,
                "token": stock.token,
                "name": stock.name,
                "score": round(stock.score, 2),
                "rank": stock.rank,
                "price_paise": stock.price_paise,
                "coverage": stock.coverage,
                "selection_reason": self._selection_reason(stock),
            })
        return shortlist

    @staticmethod
    def _selection_reason(stock) -> str:
        parts = [f"rank #{stock.rank}", f"score {stock.score:.1f}/100"]
        if stock.price_paise:
            parts.append(f"price INR {stock.price_paise / 100:.2f}")
        if stock.average_volume:
            parts.append(f"avg volume {stock.average_volume:,.0f}")
        if stock.atr_pct is not None:
            parts.append(f"ATR {stock.atr_pct:.2%}")
        if stock.relative_volume is not None:
            parts.append(f"relative volume {stock.relative_volume:.2f}x")
        completeness = (stock.coverage or {}).get("completeness_window")
        if completeness is not None:
            parts.append(f"daily coverage {completeness:.0%}")
        return "; ".join(parts)

    def _live_candle_freshness(
        self, cleaned: Sequence[Candle], provenance: Mapping[str, object]
    ) -> tuple[Optional[str], Optional[float], Optional[str]]:
        """Return ``(entry_block_reason, age_seconds, latest_completed_bar_at)``.

        Freshness is measured from the latest minute bar that had fully closed
        at the provider's observation instant. Missing or unparseable
        observation metadata fails closed for new entries; strategy SELL exits
        remain evaluable. Callers must not use this gate to suppress exits.
        """
        raw_observed = provenance.get("observed_at")
        if not isinstance(raw_observed, str) or not raw_observed.strip():
            return (
                "Live candle freshness unverified: provider observation time is missing.",
                None,
                None,
            )
        try:
            observed = datetime.fromisoformat(raw_observed.strip().replace("Z", "+00:00"))
            if observed.tzinfo is None:
                raise ValueError("naive observation time")
            observed = observed.astimezone(UTC)
        except ValueError:
            return (
                "Live candle freshness unverified: provider observation time is invalid.",
                None,
                None,
            )
        completed = [
            candle for candle in cleaned
            if candle.trade_timestamp.astimezone(UTC) + timedelta(minutes=1) <= observed
        ]
        if not completed:
            return (
                "Incomplete live candle data: no minute bar had completed by the "
                f"observation time {observed.isoformat()}.",
                None,
                None,
            )
        latest = max(completed, key=lambda candle: candle.trade_timestamp)
        latest_close = latest.trade_timestamp.astimezone(UTC) + timedelta(minutes=1)
        age = max(0.0, (observed - latest_close).total_seconds())
        if age > self.max_candle_age_seconds:
            return (
                f"Stale live minute candles: latest completed bar closed {age:.1f}s "
                f"before observation (limit {self.max_candle_age_seconds}s); "
                "new PAPER entries blocked.",
                round(age, 3),
                latest_close.astimezone(IST).isoformat(),
            )
        return None, round(age, 3), latest_close.astimezone(IST).isoformat()

    def _evaluate_live_symbol(self, symbol: str, token: str) -> SymbolEvaluation:
        """Evaluate one symbol on today's live read-only minute bars.

        Live PAPER validation is prospective: partial sessions are valid,
        no historical completeness grid is applied, and nothing is written
        to the historical cache or applied to holdout decisions.
        """
        if not NSE_CALENDAR.is_trading_day(self.as_of):
            return SymbolEvaluation(
                symbol, token, self.as_of, [],
                rejection_reason=f"No NSE trading session expected for {self.as_of.isoformat()}.",
                data_source="live_unavailable",
                provenance={"source": "live_unavailable", "signal_mode": "live"},
            )
        try:
            result = self.live_candles(symbol, token, self.as_of)
            if not isinstance(result, tuple) or len(result) != 2:
                raise ValueError("Live candle provider must return (candles, provenance).")
            raw_candles, raw_provenance = result
            if not isinstance(raw_provenance, Mapping):
                raise ValueError("Live candle provenance must be a mapping.")
            provenance = dict(raw_provenance)
        except Exception as exc:
            logger.warning("Live candles unavailable for %s: %s", symbol, exc)
            detail = f"{type(exc).__name__}: {exc}"[:250]
            return SymbolEvaluation(
                symbol=symbol,
                token=token,
                as_of=self.as_of,
                signals=[],
                rejection_reason=(
                    f"Live market data unavailable for {self.as_of.isoformat()}: {detail}"
                ),
                data_source="live_unavailable",
                provenance={
                    "source": "live_unavailable",
                    "signal_mode": "live",
                    "observed_at": None,
                    "error": detail,
                    "cache_written": False,
                    "holdout_touched": False,
                },
            )

        opening, closing = _session_bounds(self.as_of)
        cleaned: list[Candle] = []
        seen: set[datetime] = set()
        invalid = 0
        for candle in raw_candles if isinstance(raw_candles, (list, tuple)) else []:
            if not isinstance(candle, Candle):
                invalid += 1
                continue
            if (
                candle.symbol != symbol
                or str(candle.token) != str(token)
                or candle.trade_date != self.as_of
                or not (opening <= candle.trade_timestamp < closing)
                or _valid_ohlc(candle) is not None
                or candle.trade_timestamp in seen
            ):
                invalid += 1
                continue
            seen.add(candle.trade_timestamp)
            cleaned.append(candle)
        cleaned.sort(key=lambda item: item.trade_timestamp)
        if self.observe_candles is not None:
            self.observe_candles(cleaned, "live_read_only")
        provenance["source"] = str(provenance.get("source") or "live_read_only")
        provenance["signal_mode"] = "live"
        provenance["trade_date"] = self.as_of.isoformat()
        provenance["bar_count"] = len(cleaned)
        provenance["cache_written"] = False
        provenance["holdout_touched"] = False
        if cleaned:
            provenance.setdefault("first_bar_at", cleaned[0].trade_timestamp.astimezone(IST).isoformat())
            provenance.setdefault("last_bar_at", cleaned[-1].trade_timestamp.astimezone(IST).isoformat())
            provenance.setdefault("first_close_inr", round(cleaned[0].close / 100.0, 2))
            provenance.setdefault("last_close_inr", round(cleaned[-1].close / 100.0, 2))
            provenance.setdefault("high_inr", round(max(item.high for item in cleaned) / 100.0, 2))
            provenance.setdefault("low_inr", round(min(item.low for item in cleaned) / 100.0, 2))
            provenance.setdefault("volume", sum(item.volume for item in cleaned))
        if invalid:
            provenance["rejected_provider_bars"] = invalid
        data_source = provenance["source"]
        if not cleaned:
            detail = (
                f"No live minute bars observed for {self.as_of.isoformat()} "
                f"(provider rows rejected: {invalid})."
            )
            return SymbolEvaluation(
                symbol=symbol,
                token=token,
                as_of=self.as_of,
                signals=[],
                rejection_reason=detail,
                candle_count=0,
                expected_bars=0,
                data_source=data_source,
                provenance=provenance,
            )

        entry_blocked_reason, candle_age, latest_completed_bar_at = (
            self._live_candle_freshness(cleaned, provenance)
        )
        provenance["max_candle_age_seconds"] = self.max_candle_age_seconds
        provenance["candle_age_seconds"] = candle_age
        provenance["latest_completed_bar_at"] = latest_completed_bar_at
        # The strategy receives the last supplied bar even when the feed also
        # carries an unfinished minute. Only attribute a completed source
        # candle when that same input bar is known to have closed.
        source_close = cleaned[-1].trade_timestamp.astimezone(IST) + timedelta(minutes=1)
        provenance["source_candle_closed_at"] = (
            latest_completed_bar_at if latest_completed_bar_at == source_close.isoformat() else None
        )
        provenance["candles_fresh"] = entry_blocked_reason is None
        if entry_blocked_reason:
            provenance["entry_blocked_reason"] = entry_blocked_reason
        signals: list[StrategyResult] = []
        failures: list[str] = []
        for name in self.strategies:
            try:
                strategy = load_strategy(name)
                signal = strategy.signal(symbol, token, cleaned, self.as_of)
                signals.append(StrategyResult(strategy=strategy.name, signal=signal))
            except Exception as exc:
                logger.warning("Strategy %s failed for %s: %s", name, symbol, exc)
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
        reason = None
        if failures and not signals:
            reason = "All strategies failed: " + "; ".join(failures)
        return SymbolEvaluation(
            symbol=symbol,
            token=token,
            as_of=self.as_of,
            signals=signals,
            rejection_reason=reason,
            entry_blocked_reason=entry_blocked_reason,
            failures=failures,
            candle_count=len(cleaned),
            expected_bars=0,
            missing_bars=0,
            unresolved_missing_bars=0,
            data_source=data_source,
            provenance=provenance,
            last_close_paise=cleaned[-1].close,
        )

    def evaluate_symbol(self, symbol: str, token: str) -> SymbolEvaluation:
        """Evaluate all strategies on one complete session or live candles."""
        if self.signal_mode == "live":
            return self._evaluate_live_symbol(symbol, token)
        if not NSE_CALENDAR.is_trading_day(self.as_of):
            return SymbolEvaluation(
                symbol, token, self.as_of, [], rejection_reason=(
                    f"No NSE trading session expected for {self.as_of.isoformat()}."
                ),
                data_source="historical_cache",
                provenance={
                    "source": "historical_cache",
                    "signal_mode": "historical",
                    "trade_date": self.as_of.isoformat(),
                    "bar_count": 0,
                    "cache_written": False,
                },
            )
        expected_map = expected_bars(self.as_of, self.as_of, "1min")
        expected = set(expected_map)
        if not expected:
            return SymbolEvaluation(
                symbol, token, self.as_of, [], rejection_reason=(
                    f"No expected minute bars for {self.as_of.isoformat()}."
                ),
                data_source="historical_cache",
                provenance={
                    "source": "historical_cache",
                    "signal_mode": "historical",
                    "trade_date": self.as_of.isoformat(),
                    "bar_count": 0,
                    "expected_bars": 0,
                    "cache_written": False,
                },
            )

        opening, closing = _session_bounds(self.as_of)
        candles = [
            bar for bar in self.cache.load_candles(
                symbol, token, opening, closing, source=HISTORY_SOURCE
            )
            if bar.trade_timestamp in expected
        ]
        if self.observe_candles is not None:
            self.observe_candles(candles, "historical_cache")
        present = {bar.trade_timestamp for bar in candles}
        missing = expected - present
        confirmed_absent = set()
        if missing:
            confirmed_fn = getattr(self.cache, "confirmed_minute_absences", None)
            if confirmed_fn is not None:
                confirmed_absent = set(confirmed_fn(
                    symbol, token, HISTORY_SOURCE, self.as_of, self.as_of
                ))
        unresolved = missing - confirmed_absent
        provenance = {
            "source": "historical_cache",
            "signal_mode": "historical",
            "trade_date": self.as_of.isoformat(),
            "bar_count": len(candles),
            "expected_bars": len(expected),
            "missing_bars": len(missing),
            "unresolved_missing_bars": len(unresolved),
            "confirmed_absent_bars": len(missing & confirmed_absent),
            "cache_written": False,
            "source_candle_closed_at": (
                candles[-1].trade_timestamp.astimezone(IST) + timedelta(minutes=1)
            ).isoformat() if candles else None,
        }
        if unresolved:
            return SymbolEvaluation(
                symbol=symbol,
                token=token,
                as_of=self.as_of,
                signals=[],
                rejection_reason=(
                    f"Incomplete minute session for {self.as_of.isoformat()}: "
                    f"{len(expected)} expected, {len(present)} present, "
                    f"{len(unresolved)} unresolved missing, "
                    f"{len(missing & confirmed_absent)} confirmed no-trade."
                ),
                candle_count=len(candles),
                expected_bars=len(expected),
                missing_bars=len(missing),
                unresolved_missing_bars=len(unresolved),
                data_source="historical_cache",
                provenance=provenance,
                last_close_paise=candles[-1].close if candles else None,
            )

        signals: list[StrategyResult] = []
        failures: list[str] = []
        for name in self.strategies:
            try:
                strategy = load_strategy(name)
                signal = strategy.signal(symbol, token, candles, self.as_of)
                signals.append(StrategyResult(strategy=strategy.name, signal=signal))
            except Exception as exc:
                logger.warning("Strategy %s failed for %s: %s", name, symbol, exc)
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
        reason = None
        if failures and not signals:
            reason = "All strategies failed: " + "; ".join(failures)
        elif not candles:
            reason = "Complete session has no traded minute candles; strategies returned HOLD."
        return SymbolEvaluation(
            symbol=symbol,
            token=token,
            as_of=self.as_of,
            signals=signals,
            rejection_reason=reason,
            failures=failures,
            candle_count=len(candles),
            expected_bars=len(expected),
            missing_bars=len(missing),
            unresolved_missing_bars=0,
            data_source="historical_cache",
            provenance=provenance,
            last_close_paise=candles[-1].close if candles else None,
        )

    def compute_signals(self, symbol: str, token: str) -> list[Signal]:
        """Backward-compatible helper returning only Signal objects."""
        return [item.signal for item in self.evaluate_symbol(symbol, token).signals]

    def _candidate_dict(
        self,
        *,
        symbol: str,
        token: str,
        name: str,
        rank,
        score,
        price_paise,
        coverage,
        selection_reason: str,
        evaluation: SymbolEvaluation,
    ) -> dict:
        live_mode = self.signal_mode == "live"
        if live_mode and evaluation.last_close_paise is not None:
            price_paise = evaluation.last_close_paise
        signals = []
        for item in evaluation.signals:
            payload = item.to_dict()
            if payload.get("side") == "BUY" and evaluation.entry_blocked_reason:
                payload["entry_blocked_reason"] = evaluation.entry_blocked_reason
            signals.append(payload)
        return {
            "symbol": symbol,
            "token": token,
            "name": name,
            "rank": rank,
            "score": round(score, 2) if score is not None else None,
            "price_paise": price_paise,
            "price_inr": round(price_paise / 100.0, 2) if price_paise else None,
            "coverage": coverage,
            "data_source": evaluation.data_source,
            "provenance": evaluation.provenance,
            "selection_reason": selection_reason,
            "rejection_reason": evaluation.rejection_reason,
            "entry_blocked_reason": evaluation.entry_blocked_reason,
            "failures": evaluation.failures,
            "candle_count": evaluation.candle_count,
            "expected_bars": evaluation.expected_bars,
            "missing_bars": evaluation.missing_bars,
            "unresolved_missing_bars": evaluation.unresolved_missing_bars,
            "signals": signals,
        }

    def _instrument_by_symbol(self) -> dict[str, dict]:
        result = {}
        for key, value in self.instruments.items():
            if isinstance(value, Mapping) and value.get("symbol"):
                result[str(value["symbol"])] = dict(value, token=str(value.get("token") or key))
        return result

    def scan(self, max_candidates: int = 20, *, include_rejected: bool = True) -> dict:
        """Rank once (or use live watchlist) and evaluate configured strategies."""
        if self.signal_mode == "live" and self.live_symbols:
            by_symbol = self._instrument_by_symbol()
            sampled: list[str] = []
            candidates: list[dict] = []
            rejected_symbols: list[dict] = []
            for symbol in self.live_symbols:
                instrument = by_symbol.get(symbol)
                if instrument is None:
                    rejected_symbols.append({
                        "symbol": symbol,
                        "token": "",
                        "reason": "Symbol not in current NSE master.",
                        "score": 0,
                    })
                    continue
                if len(sampled) >= max_candidates:
                    break
                sampled.append(symbol)
                token = str(instrument["token"])
                evaluation = self.evaluate_symbol(symbol, token)
                selection_reason = (
                    f"Configured live watchlist symbol; {evaluation.candle_count} live "
                    f"1-min bar(s) observed for {self.as_of.isoformat()}."
                )
                candidates.append(self._candidate_dict(
                    symbol=symbol,
                    token=token,
                    name=str(instrument.get("name") or ""),
                    rank=None,
                    score=None,
                    price_paise=evaluation.last_close_paise,
                    coverage={},
                    selection_reason=selection_reason,
                    evaluation=evaluation,
                ))
            return {
                "as_of": self.as_of.isoformat(),
                "signal_mode": "live",
                "data_source": "live_read_only",
                "selection_source": "live_watchlist",
                "universe_size": len(self.instruments),
                "master_size": len(self.instruments),
                "screened_count": 0,
                "shortlist_size": len(sampled),
                "sampled_count": len(sampled),
                "sampled_symbols": list(sampled),
                "candidate_limit": max_candidates,
                "evaluated_count": len(candidates),
                "candidates": candidates,
                "rejected": rejected_symbols,
                "rejected_count": len(rejected_symbols),
                "config": {"live_symbols": list(self.live_symbols)},
            }

        result = self.rank_once()
        candidates = []
        sampled = []
        for stock in result.shortlist[:max_candidates]:
            evaluation = self.evaluate_symbol(stock.symbol, stock.token)
            sampled.append(stock.symbol)
            candidates.append(self._candidate_dict(
                symbol=stock.symbol,
                token=stock.token,
                name=stock.name,
                rank=stock.rank,
                score=stock.score,
                price_paise=stock.price_paise,
                coverage=stock.coverage,
                selection_reason=self._selection_reason(stock),
                evaluation=evaluation,
            ))
        rejected = []
        if include_rejected:
            for stock in result.rejected:
                rejected.append({
                    "symbol": stock.symbol,
                    "token": stock.token,
                    "reason": stock.rejection_reason or "Screened out",
                    "score": round(stock.score, 2),
                })
        live_mode = self.signal_mode == "live"
        return {
            "as_of": self.as_of.isoformat(),
            "signal_mode": self.signal_mode,
            "data_source": "live_read_only" if live_mode else "historical_cache",
            "selection_source": "market_ranking",
            "universe_size": result.universe_size,
            "master_size": len(self.instruments),
            "screened_count": result.screened_count,
            "shortlist_size": len(result.shortlist),
            "sampled_count": len(sampled),
            "sampled_symbols": sampled,
            "candidate_limit": max_candidates,
            "evaluated_count": len(candidates),
            "candidates": candidates,
            "rejected": rejected,
            "rejected_count": len(result.rejected),
            "config": result.config,
        }


class DecisionEngine:
    """PAPER-only entry/exit simulator with budget and risk controls."""

    def __init__(
        self,
        signal_feed: StrategySignalFeed,
        *,
        starting_capital_inr: Decimal = Decimal("100000.00"),
        max_concurrent_positions: int = DEFAULT_MAX_CONCURRENT_POSITIONS,
        max_daily_entries: int = DEFAULT_MAX_DAILY_ENTRIES,
        max_daily_loss_inr: Decimal = DEFAULT_MAX_DAILY_LOSS_INR,
        max_position_size_inr: Decimal = DEFAULT_MAX_POSITION_SIZE_INR,
        risk_per_trade_inr: Decimal = DEFAULT_RISK_PER_TRADE_INR,
        slippage_bps: int = DEFAULT_SLIPPAGE_BPS,
        max_quote_age_seconds: int = 60,
        entry_start: time = ENTRY_WINDOW_START,
        entry_end: time = ENTRY_WINDOW_END,
        exit_after: time = MIS_BROKER_CUTOFF,
        advance_exit_start: Optional[time] = None,
        close_time: time = SESSION_CLOSE,
        session_date: Optional[date] = None,
    ):
        self.signal_feed = signal_feed
        self.starting_capital_paise = _money_paise(starting_capital_inr, "starting_capital_inr")
        self.max_position_size_paise = _money_paise(max_position_size_inr, "max_position_size_inr")
        self.risk_per_trade_paise = _money_paise(risk_per_trade_inr, "risk_per_trade_inr")
        self.max_daily_loss_paise = _money_paise(max_daily_loss_inr, "max_daily_loss_inr")
        self.max_concurrent_positions = int(max_concurrent_positions)
        self.max_daily_entries = int(max_daily_entries)
        if self.max_concurrent_positions < 1:
            raise ValueError("max_concurrent_positions must be positive")
        if self.max_daily_entries < 1:
            raise ValueError("max_daily_entries must be positive")
        self.slippage_bps = int(slippage_bps)
        if not 0 <= self.slippage_bps <= 1000:
            raise ValueError("slippage_bps must be between 0 and 1000")
        self.max_quote_age_seconds = int(max_quote_age_seconds)
        self.entry_start = entry_start
        self.entry_end = min(entry_end, MIS_ENTRY_END)
        self.exit_after = min(exit_after, MIS_BROKER_CUTOFF)
        self.advance_exit_start = min(self.exit_after, advance_exit_start) if advance_exit_start else None
        self.close_time = close_time
        self.session_date = session_date or getattr(signal_feed, "as_of", None)

        self.open_positions: dict[str, OpenPaperPosition] = {}
        self.closed_trades: list[ClosedPaperTrade] = []
        self.fills: list[dict] = []
        self.cash_paise = self.starting_capital_paise
        self.fees_paid_paise = 0
        self.realized_pnl_paise = 0
        self.daily_entries: dict[date, int] = {}
        self.daily_realized_pnl: dict[date, int] = {}
        self.daily_reserved_paise: dict[date, int] = {}
        self.daily_halted: dict[date, bool] = {}
        self.last_reason = ""
        self.last_closed_trade: Optional[ClosedPaperTrade] = None
        self.peak_equity_paise = self.starting_capital_paise
        self.max_drawdown_paise = 0

    @property
    def current_capital_paise(self) -> int:
        return self.cash_paise

    @staticmethod
    def _quote_price(raw: object) -> Optional[int]:
        if isinstance(raw, Mapping):
            raw = raw.get("bid_paise", raw.get("bid"))
        return _positive_price_paise(raw)

    def marked_equity_paise(self, current_prices: Optional[Mapping[str, object]] = None) -> int:
        """Cash plus liquidation value of open positions using current bids.

        Positions without a usable quote are carried at cost basis and never
        marked with fabricated prices.
        """
        prices = current_prices or {}
        value = self.cash_paise
        for symbol, position in self.open_positions.items():
            bid = self._quote_price(prices.get(symbol))
            if bid is None:
                value += position.cost_basis_paise
                continue
            exit_price = self._apply_slippage(bid, "SELL")
            notional = exit_price * position.quantity
            fee = self._estimate_fees(symbol, "S", exit_price, position.quantity)
            value += max(0, notional - fee)
        return value

    def unpriced_symbols(self, current_prices: Optional[Mapping[str, object]] = None) -> list[str]:
        prices = current_prices or {}
        return sorted(
            symbol for symbol in self.open_positions
            if self._quote_price(prices.get(symbol)) is None
        )

    def unrealized_pnl_paise(self, current_prices: Optional[Mapping[str, object]] = None) -> int:
        """Mark-to-bid net unrealized P&L (exit slippage and exit fee included).

        Fees are the *estimated* exit fee only here (entry fees are already part
        of cost basis); realized closed-trade metrics count entry+exit fees once.
        """
        prices = current_prices or {}
        total = 0
        for symbol, position in self.open_positions.items():
            bid = self._quote_price(prices.get(symbol))
            if bid is None:
                continue
            exit_price = self._apply_slippage(bid, "SELL")
            notional = exit_price * position.quantity
            fee = self._estimate_fees(symbol, "S", exit_price, position.quantity)
            total += max(0, notional - fee) - position.cost_basis_paise
        return total

    def observe_equity(self, equity_paise: int) -> dict:
        """Track running peak equity and maximum drawdown for this book."""
        value = int(equity_paise)
        if value > self.peak_equity_paise:
            self.peak_equity_paise = value
        drawdown = max(0, self.peak_equity_paise - value)
        if drawdown > self.max_drawdown_paise:
            self.max_drawdown_paise = drawdown
        return {
            "equity_paise": value,
            "peak_equity_paise": self.peak_equity_paise,
            "drawdown_paise": drawdown,
            "max_drawdown_paise": self.max_drawdown_paise,
        }

    def _apply_slippage(self, price_paise: int, side: str) -> int:
        if price_paise <= 0:
            return 1
        if self.slippage_bps <= 0:
            return price_paise
        factor = (Decimal(10000 + self.slippage_bps)
                  if side == "BUY" else Decimal(10000 - self.slippage_bps)) / Decimal(10000)
        return max(1, int((Decimal(price_paise) * factor).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP)))

    def _estimate_fees(self, symbol: str, side: str, price_paise: int, quantity: int) -> int:
        charge_side = {"B": "B", "S": "S", "BUY": "B", "SELL": "S"}.get(str(side).upper())
        if charge_side is None:
            raise ValueError("Charge side must be B/S or BUY/SELL")
        if quantity < 1 or price_paise < 1:
            return 0
        result = estimate_charges("MIS", charge_side, Decimal(price_paise) / Decimal(100), quantity)
        return int((Decimal(result["total"]) * 100).quantize(
            Decimal("1"), rounding=ROUND_HALF_UP))

    def _can_enter(self, symbol: str, trade_date: date, now_time: time) -> tuple[bool, str]:
        if not (self.entry_start <= now_time < self.entry_end):
            return False, (
                f"Outside entry window ({self.entry_start.strftime('%H:%M')}-"
                f"{self.entry_end.strftime('%H:%M')} IST)."
            )
        if now_time >= MIS_BROKER_CUTOFF:
            return False, f"After MIS cutoff ({MIS_BROKER_CUTOFF.strftime('%H:%M')} IST)."
        if symbol in self.open_positions:
            return False, f"Already have an open position in {symbol}."
        if len(self.open_positions) >= self.max_concurrent_positions:
            return False, f"Max concurrent positions ({self.max_concurrent_positions}) reached."
        entries_today = self.daily_entries.get(trade_date, 0)
        if entries_today >= self.max_daily_entries:
            return False, f"Max daily entries ({self.max_daily_entries}) reached."
        pnl_today = self.daily_realized_pnl.get(trade_date, 0)
        if self.daily_halted.get(trade_date) or pnl_today <= -self.max_daily_loss_paise:
            return False, (
                f"Daily loss limit ({self.max_daily_loss_paise / 100:.2f} INR) reached."
            )
        return True, "OK"

    def _compute_position_size(
        self,
        entry_paise: int,
        stop_paise: Optional[int],
        available_paise: Optional[int] = None,
    ) -> int:
        if entry_paise <= 0 or stop_paise is None or stop_paise <= 0 or stop_paise >= entry_paise:
            return 0
        available = self.cash_paise if available_paise is None else max(0, available_paise)
        upper = min(
            self.max_position_size_paise // entry_paise,
            available // entry_paise,
        )
        if upper <= 0:
            return 0
        risk_per_share = entry_paise - stop_paise

        def feasible(qty: int) -> bool:
            if qty < 1:
                return True
            entry_fee = self._estimate_fees("", "B", entry_paise, qty)
            stop_fee = self._estimate_fees("", "S", stop_paise, qty)
            cost = qty * entry_paise + entry_fee
            risk = qty * risk_per_share + entry_fee + stop_fee
            return (cost <= available
                    and qty * entry_paise <= self.max_position_size_paise
                    and risk <= self.risk_per_trade_paise)

        low, high = 0, upper
        while low < high:
            mid = (low + high + 1) // 2
            if feasible(mid):
                low = mid
            else:
                high = mid - 1
        return low

    def _aware_now(self, now: Optional[datetime]) -> datetime:
        value = now or datetime.now(IST)
        if value.tzinfo is None:
            raise ValueError("Engine clock must be timezone-aware")
        return value.astimezone(IST)

    def process_signal(
        self,
        signal: Signal,
        now: Optional[datetime] = None,
        *,
        strategy: Optional[str] = None,
        ask_paise: Optional[int] = None,
        bid_paise: Optional[int] = None,
    ) -> Optional[SignalProposal]:
        """Convert a signal into a proposal without mutating engine state."""
        current = self._aware_now(now)
        trade_date = current.date()
        now_time = current.time()
        strategy_name = strategy or signal.indicators.get("strategy", "unknown")
        side = signal.side.upper() if isinstance(signal.side, str) else "HOLD"

        if side == "HOLD":
            self.last_reason = signal.reason or "HOLD signal"
            return None

        if side == "BUY":
            can_enter, reason = self._can_enter(signal.symbol, trade_date, now_time)
            if not can_enter:
                self.last_reason = reason
                return None
            raw_price = ask_paise if ask_paise is not None else (
                signal.entry_paise if signal.entry_paise is not None else None)
            if raw_price is None or raw_price <= 0:
                self.last_reason = "No valid quote or signal entry price."
                return None
            fill_price = self._apply_slippage(int(raw_price), "BUY")
            if signal.stop_paise is None or signal.target_paise is None:
                self.last_reason = "Strategy signal is missing a stop or target."
                return None
            stop, target = int(signal.stop_paise), int(signal.target_paise)
            if stop >= fill_price:
                self.last_reason = (
                    f"Entry INR {fill_price / 100:.2f} is at or below strategy stop "
                    f"INR {stop / 100:.2f}."
                )
                return None
            if target <= fill_price:
                self.last_reason = (
                    f"Entry INR {fill_price / 100:.2f} is at or above strategy target "
                    f"INR {target / 100:.2f}."
                )
                return None
            quantity = self._compute_position_size(fill_price, stop)
            if quantity < 1:
                self.last_reason = (
                    "Insufficient cash, position cap or risk budget for one share."
                )
                return None
            entry_fee = self._estimate_fees(signal.symbol, "B", fill_price, quantity)
            exit_fee = self._estimate_fees(signal.symbol, "S", stop, quantity)
            return SignalProposal(
                symbol=signal.symbol,
                token=signal.token,
                side="BUY",
                strategy=strategy_name,
                confidence=float(signal.confidence),
                entry_paise=fill_price,
                stop_paise=stop,
                target_paise=target,
                quantity=quantity,
                risk_per_share_paise=fill_price - stop,
                estimated_entry_fee_paise=entry_fee,
                estimated_exit_fee_paise=exit_fee,
                reason=signal.reason,
                as_of=trade_date,
                timestamp=current,
                signal_date=signal.as_of,
            )

        if side == "SELL":
            position = self.open_positions.get(signal.symbol)
            if position is None:
                self.last_reason = f"No open PAPER position in {signal.symbol} to exit."
                return None
            raw_price = bid_paise if bid_paise is not None else (
                signal.entry_paise if signal.entry_paise is not None else None)
            if raw_price is None or raw_price <= 0:
                self.last_reason = "No valid exit quote or signal price."
                return None
            fill_price = self._apply_slippage(int(raw_price), "SELL")
            exit_fee = self._estimate_fees(signal.symbol, "S", fill_price, position.quantity)
            return SignalProposal(
                symbol=signal.symbol,
                token=signal.token,
                side="SELL",
                strategy=position.strategy,
                confidence=float(signal.confidence),
                entry_paise=fill_price,
                stop_paise=position.stop_paise,
                target_paise=position.target_paise,
                quantity=position.quantity,
                risk_per_share_paise=None,
                estimated_entry_fee_paise=0,
                estimated_exit_fee_paise=exit_fee,
                reason=f"{strategy_name} exit: {signal.reason}",
                as_of=trade_date,
                timestamp=current,
                signal_date=signal.as_of,
            )

        self.last_reason = f"Unsupported signal side: {signal.side!r}"
        return None

    def execute_proposal(
        self, proposal: SignalProposal
    ) -> Optional[OpenPaperPosition | ClosedPaperTrade]:
        """Book a PAPER BUY proposal or close an existing long on a SELL proposal."""
        current = self._aware_now(proposal.timestamp)
        trade_date = current.date()
        if proposal.side == "SELL":
            position = self.open_positions.get(proposal.symbol)
            if position is None or position.quantity != proposal.quantity:
                self.last_reason = f"No matching open PAPER position for {proposal.symbol}."
                return None
            return self.close_position(
                proposal.symbol,
                proposal.entry_paise,
                current,
                trade_date,
                reason=proposal.reason,
                exit_reason="strategy_exit",
            )

        if proposal.side != "BUY":
            self.last_reason = f"Unsupported proposal side: {proposal.side!r}"
            return None
        can_enter, reason = self._can_enter(proposal.symbol, trade_date, current.time())
        if not can_enter:
            self.last_reason = reason
            return None
        if proposal.quantity < 1:
            self.last_reason = "Proposal quantity must be positive."
            return None
        stop, target = proposal.stop_paise, proposal.target_paise
        if stop is None or target is None or not stop < proposal.entry_paise < target:
            self.last_reason = "Proposal stop/entry/target are not ordered correctly."
            return None
        entry_fee = self._estimate_fees(
            proposal.symbol, "B", proposal.entry_paise, proposal.quantity)
        cost = proposal.quantity * proposal.entry_paise + entry_fee
        if proposal.quantity * proposal.entry_paise > self.max_position_size_paise:
            self.last_reason = "Position notional exceeds the configured maximum."
            return None
        if cost > self.cash_paise:
            self.last_reason = "Insufficient paper cash for this entry."
            return None
        stop_fee = self._estimate_fees(proposal.symbol, "S", stop, proposal.quantity)
        planned_risk = (proposal.quantity * (proposal.entry_paise - stop)
                        + entry_fee + stop_fee)
        if planned_risk > self.risk_per_trade_paise:
            self.last_reason = "Planned loss exceeds the per-entry risk limit."
            return None

        self.cash_paise -= cost
        self.fees_paid_paise += entry_fee
        self.daily_entries[trade_date] = self.daily_entries.get(trade_date, 0) + 1
        self.daily_reserved_paise[trade_date] = (
            self.daily_reserved_paise.get(trade_date, 0) + cost
        )
        position = OpenPaperPosition(
            symbol=proposal.symbol,
            token=proposal.token,
            side="BUY",
            quantity=proposal.quantity,
            entry_price_paise=proposal.entry_paise,
            entry_date=trade_date,
            stop_paise=stop,
            target_paise=target,
            entry_fee_paise=entry_fee,
            risk_per_share_paise=proposal.entry_paise - stop,
            strategy=proposal.strategy,
            signal_confidence=proposal.confidence,
            signal_reason=proposal.reason,
            entry_timestamp=current,
            planned_risk_paise=planned_risk,
        )
        self.open_positions[proposal.symbol] = position
        self.fills.append({
            "at": current.isoformat(),
            "symbol": proposal.symbol,
            "side": "BUY",
            "qty": proposal.quantity,
            "price": proposal.entry_paise,
            "fee": entry_fee,
            "pnl": 0,
            "reason": f"{proposal.strategy}: {proposal.reason}",
            "strategy": proposal.strategy,
            "exit_reason": None,
        })
        return position

    def close_position(
        self,
        symbol: str,
        exit_price_paise: int,
        now: datetime,
        trade_date: date,
        *,
        reason: str,
        exit_reason: str,
    ) -> Optional[ClosedPaperTrade]:
        position = self.open_positions.get(symbol)
        if position is None:
            self.last_reason = f"No open PAPER position in {symbol}."
            return None
        current = self._aware_now(now)
        exit_fee = self._estimate_fees(symbol, "S", exit_price_paise, position.quantity)
        gross_pnl = (exit_price_paise - position.entry_price_paise) * position.quantity
        proceeds = exit_price_paise * position.quantity - exit_fee
        net_pnl = gross_pnl - position.entry_fee_paise - exit_fee

        self.cash_paise += proceeds
        self.fees_paid_paise += exit_fee
        self.realized_pnl_paise += net_pnl
        self.daily_realized_pnl[trade_date] = (
            self.daily_realized_pnl.get(trade_date, 0) + net_pnl
        )
        reservation_day = position.entry_date
        self.daily_reserved_paise[reservation_day] = max(
            0,
            self.daily_reserved_paise.get(reservation_day, 0) - position.cost_basis_paise,
        )
        if self.daily_realized_pnl[trade_date] <= -self.max_daily_loss_paise:
            self.daily_halted[trade_date] = True

        del self.open_positions[symbol]
        trade = ClosedPaperTrade(
            symbol=symbol,
            token=position.token,
            strategy=position.strategy,
            side=position.side,
            quantity=position.quantity,
            entry_price_paise=position.entry_price_paise,
            exit_price_paise=exit_price_paise,
            entry_date=position.entry_date,
            exit_date=trade_date,
            entry_fee_paise=position.entry_fee_paise,
            exit_fee_paise=exit_fee,
            gross_pnl_paise=gross_pnl,
            exit_reason=exit_reason,
            signal_confidence=position.signal_confidence,
            entry_at=position.entry_timestamp,
            exit_at=current,
            planned_risk_paise=position.planned_risk_paise,
        )
        self.closed_trades.append(trade)
        self.last_closed_trade = trade
        self.fills.append({
            "at": current.isoformat(),
            "symbol": symbol,
            "side": "SELL",
            "qty": position.quantity,
            "price": exit_price_paise,
            "fee": exit_fee,
            "pnl": net_pnl,
            "reason": f"{exit_reason}: {reason}",
            "strategy": position.strategy,
            "exit_reason": exit_reason,
        })
        return trade

    def check_exits(
        self,
        current_prices: Mapping[str, object],
        now: Optional[datetime] = None,
    ) -> list[ClosedPaperTrade]:
        """Close positions on stop, target, MIS cutoff or session close."""
        current = self._aware_now(now)
        trade_date = current.date()
        now_time = current.time()
        closed: list[ClosedPaperTrade] = []
        for symbol in list(self.open_positions.keys()):
            position = self.open_positions[symbol]
            raw = current_prices.get(symbol)
            if raw is None:
                continue
            if isinstance(raw, Mapping):
                raw = raw.get("bid_paise", raw.get("bid"))
            if raw is None:
                continue
            price = int(raw)
            if price <= 0:
                continue
            exit_reason = None
            reason = ""
            if position.side == "BUY":
                if position.stop_paise is not None and price <= position.stop_paise:
                    exit_reason = "stop"
                    reason = (
                        f"Stop triggered at bid INR {price / 100:.2f} "
                        f"(stop INR {position.stop_paise / 100:.2f})."
                    )
                elif position.target_paise is not None and price >= position.target_paise:
                    exit_reason = "target"
                    reason = (
                        f"Target reached at bid INR {price / 100:.2f} "
                        f"(target INR {position.target_paise / 100:.2f})."
                    )
            else:
                if position.stop_paise is not None and price >= position.stop_paise:
                    exit_reason, reason = "stop", "Short stop triggered."
                elif position.target_paise is not None and price <= position.target_paise:
                    exit_reason, reason = "target", "Short target reached."
            if exit_reason is None:
                if now_time >= MIS_BROKER_CUTOFF:
                    exit_reason = "mis_cutoff"
                    reason = f"Mandatory MIS intraday exit cutoff ({MIS_BROKER_CUTOFF})."
                elif now_time >= self.exit_after:
                    exit_reason = "session_exit"
                    reason = f"Scheduled intraday exit at {self.exit_after}."
                elif self.advance_exit_start is not None and now_time >= self.advance_exit_start:
                    exit_reason = "mis_cutoff" if self.exit_after == MIS_BROKER_CUTOFF else "session_exit"
                    reason = f"Advance exit buffer before the scheduled {self.exit_after} IST deadline."
                elif now_time >= self.close_time:
                    exit_reason = "session_close"
                    reason = f"Session close reached at {self.close_time}."
            if exit_reason is None:
                continue
            exit_side = "SELL" if position.side == "BUY" else "BUY"
            exit_price = self._apply_slippage(price, exit_side)
            trade = self.close_position(
                symbol, exit_price, current, trade_date,
                reason=reason, exit_reason=exit_reason,
            )
            if trade is not None:
                closed.append(trade)
        return closed

    def status(self, as_of: Optional[date] = None) -> dict:
        day = as_of or self.session_date or current_trading_date()
        deployed = sum(pos.cost_basis_paise for pos in self.open_positions.values())
        return {
            "capital_inr": round(self.cash_paise / 100.0, 2),
            "cash_inr": round(self.cash_paise / 100.0, 2),
            "starting_capital_inr": round(self.starting_capital_paise / 100.0, 2),
            "deployed_inr": round(deployed / 100.0, 2),
            "fees_paid_inr": round(self.fees_paid_paise / 100.0, 2),
            "realized_pnl_inr": round(self.realized_pnl_paise / 100.0, 2),
            "open_positions": {
                sym: {
                    "quantity": pos.quantity,
                    "entry_price_inr": round(pos.entry_price_paise / 100.0, 2),
                    "strategy": pos.strategy,
                    "stop_inr": round(pos.stop_paise / 100.0, 2) if pos.stop_paise else None,
                    "target_inr": round(pos.target_paise / 100.0, 2) if pos.target_paise else None,
                }
                for sym, pos in self.open_positions.items()
            },
            "open_position_count": len(self.open_positions),
            "closed_trades_count": len(self.closed_trades),
            "daily_entries": self.daily_entries.get(day, 0),
            "daily_realized_pnl_inr": round(self.daily_realized_pnl.get(day, 0) / 100.0, 2),
            "daily_reserved_inr": round(self.daily_reserved_paise.get(day, 0) / 100.0, 2),
            "daily_halted": bool(self.daily_halted.get(day, False)),
            "limits": {
                "max_concurrent_positions": self.max_concurrent_positions,
                "max_daily_entries": self.max_daily_entries,
                "max_daily_loss_inr": round(self.max_daily_loss_paise / 100.0, 2),
                "max_position_size_inr": round(self.max_position_size_paise / 100.0, 2),
                "risk_per_trade_inr": round(self.risk_per_trade_paise / 100.0, 2),
            },
        }

    def performance_report(self, as_of: Optional[date] = None) -> dict:
        report_day = as_of or self.session_date or current_trading_date()
        return summarize_closed_trades(
            self.closed_trades,
            as_of=report_day,
            open_positions=len(self.open_positions),
            fees_paid_paise=self.fees_paid_paise,
            realized_pnl_paise=self.realized_pnl_paise,
        )


class PaperStrategySession:
    """Stateful PAPER-only strategy trading session (no threading or I/O)."""

    evaluation_mode = "shared"

    def __init__(
        self,
        cache: HistoricalCache,
        instruments: Mapping[str, dict],
        *,
        as_of: Optional[date] = None,
        session_date: Optional[date] = None,
        strategies: Optional[Sequence[str]] = None,
        starting_capital_inr: Decimal = Decimal("100000.00"),
        max_candidates: int = 20,
        lookback_days: int = 90,
        ranking_config: Optional[Mapping[str, object]] = None,
        signal_mode: str = DEFAULT_SIGNAL_MODE,
        live_candles=None,
        live_symbols: Optional[Sequence[str]] = None,
        max_candle_age_seconds: int = DEFAULT_MAX_CANDLE_AGE_SECONDS,
        **engine_kwargs,
    ):
        self.as_of = as_of or current_trading_date()
        self.session_date = session_date or self.as_of
        self.signal_mode = signal_mode
        self.live_symbols = list(live_symbols or [])
        self.signal_feed = StrategySignalFeed(
            cache, instruments, strategies, as_of=self.as_of,
            lookback_days=lookback_days, ranking_config=ranking_config,
            signal_mode=signal_mode, live_candles=live_candles,
            live_symbols=self.live_symbols,
            max_candle_age_seconds=max_candle_age_seconds,
        )
        engine_kwargs.pop("session_date", None)
        self.decision_engine = DecisionEngine(
            self.signal_feed,
            starting_capital_inr=starting_capital_inr,
            session_date=self.session_date,
            **engine_kwargs,
        )
        self.max_candidates = int(max_candidates)
        self.last_scan: Optional[dict] = None
        self.last_quotes: dict[str, dict] = {}
        self._evaluated_signals: set[tuple] = set()
        self.observe_evaluation = None
        self._scan_generation = 0

    def run_scan(self, max_candidates: Optional[int] = None) -> dict:
        scan = self.signal_feed.scan(
            self.max_candidates if max_candidates is None else int(max_candidates)
        )
        self.accept_scan(scan)
        return scan

    def accept_scan(self, scan: dict) -> None:
        self.last_scan = scan
        self._scan_generation += 1
        self._evaluated_signals.clear()

    def _iter_signals(self):
        if not self.last_scan:
            return
        for candidate in self.last_scan.get("candidates", []):
            symbol = candidate["symbol"]
            token = candidate["token"]
            candidate_block = candidate.get("entry_blocked_reason")
            for item in candidate.get("signals", []):
                if (
                    candidate_block
                    and isinstance(item, dict)
                    and item.get("side") == "BUY"
                    and not item.get("entry_blocked_reason")
                ):
                    item = {**item, "entry_blocked_reason": candidate_block}
                yield symbol, token, item

    def _engine_equity_paise(self, engine: DecisionEngine, current_prices: Mapping[str, object]) -> int:
        return engine.marked_equity_paise(current_prices)

    def process_quotes(
        self,
        quotes: Mapping[str, Mapping[str, object]],
        now: datetime,
        *,
        paused: bool = False,
    ) -> dict:
        """Evaluate exits and entries against validated fresh quotes.

        ``quotes`` maps symbol -> normalized quote with integer paise
        ``bid_paise``/``ask_paise``. Only symbols with a fresh validated quote
        may trade. The validated snapshot is frozen once and shared read-only
        across every strategy book; no book can mutate it. Returns events,
        fills and rejections for the caller to log.
        """
        if now.tzinfo is None:
            raise ValueError("Session clock must be timezone-aware")
        current = now.astimezone(IST)
        source = quotes if isinstance(quotes, Mapping) else {}
        snapshot = MappingProxyType({
            str(symbol): MappingProxyType(dict(quote))
            for symbol, quote in source.items()
            if isinstance(quote, Mapping)
        })
        self.last_quotes = snapshot
        events: list[dict] = []
        fills: list[dict] = []
        rejections: list[str] = []

        def event(kind: str, symbol: str, detail: str):
            events.append({"at": current.isoformat(), "kind": kind,
                           "symbol": symbol, "detail": detail})

        # 1. Stop/target/scheduled/MIS exit checks use current bids. Malformed
        # or missing quote fields are skipped; no position is priced by a guess.
        prices: dict[str, tuple[int, int]] = {}
        for symbol, quote in snapshot.items():
            pair = _usable_quote(quote)
            if pair is not None:
                prices[symbol] = pair
        bid_map = {symbol: pair[0] for symbol, pair in prices.items()}
        first_exit_fill = len(self.decision_engine.fills)
        exits = self.decision_engine.check_exits(bid_map, current)
        for trade, fill in zip(exits, self.decision_engine.fills[first_exit_fill:], strict=True):
            fills.append(fill)
            event(
                "FILL", trade.symbol,
                f"SELL {trade.quantity} at INR {trade.exit_price_paise / 100:.2f}; "
                f"{trade.exit_reason}; net P&L INR {trade.net_pnl_paise / 100:.2f}; "
                f"{fill['reason']}",
            )
            event(
                "SELL", trade.symbol,
                f"{trade.exit_reason} exit via {trade.strategy}; "
                f"qty {trade.quantity}, net P&L INR {trade.net_pnl_paise / 100:.2f}.",
            )

        # 2. Strategy SELL exits for open positions, then BUY entries.
        actionable = []
        for symbol, token, item in self._iter_signals():
            side = item.get("side", "HOLD")
            if side not in ("BUY", "SELL"):
                continue
            key = (self._scan_generation, symbol, item.get("strategy"), side)
            if key in self._evaluated_signals:
                continue
            actionable.append((symbol, token, item, key))
        # Exits first; higher confidence first within each side.
        actionable.sort(key=lambda row: (
            0 if row[2].get("side") == "SELL" else 1,
            -float(row[2].get("confidence") or 0),
            str(row[2].get("strategy") or ""),
            row[0],
        ))
        entered_symbols: set[str] = set()
        for symbol, token, item, key in actionable:
            side = item["side"]
            quote = snapshot.get(symbol)
            if quote is None:
                continue
            strategy_name = str(item.get("strategy") or "unknown")
            if self.observe_evaluation is not None:
                self.observe_evaluation(current, symbol, token, strategy_name, side, quote)
            if side == "SELL":
                if symbol not in self.decision_engine.open_positions:
                    # A SELL signal without a long position is not a short entry.
                    if key not in self._evaluated_signals:
                        self._evaluated_signals.add(key)
                        reason = "No open PAPER position (long-only session)."
                        rejections.append(f"{symbol} {strategy_name} SELL: {reason}")
                        event("BLOCK", symbol, f"{strategy_name} SELL rejected: {reason}")
                    continue
                if symbol in entered_symbols:
                    continue
                pair = prices.get(symbol)
                if pair is None:
                    continue
                self._evaluated_signals.add(key)
                signal = self._signal_from_dict(symbol, token, item)
                proposal = self.decision_engine.process_signal(
                    signal, current, strategy=strategy_name,
                    bid_paise=pair[0],
                )
                if proposal is None:
                    reason = self.decision_engine.last_reason
                    rejections.append(f"{symbol} {strategy_name} SELL: {reason}")
                    event("BLOCK", symbol, f"{strategy_name} SELL rejected: {reason}")
                    continue
                outcome = self.decision_engine.execute_proposal(proposal)
                if isinstance(outcome, ClosedPaperTrade):
                    trade = outcome
                    fill = self.decision_engine.fills[-1]
                    fills.append(fill)
                    entered_symbols.add(symbol)
                    event(
                        "FILL", symbol,
                        f"SELL {trade.quantity} at INR {trade.exit_price_paise / 100:.2f}; "
                        f"strategy_exit; net P&L INR {trade.net_pnl_paise / 100:.2f}; "
                        f"{fill['reason']}",
                    )
                    event(
                        "SELL", symbol,
                        f"Strategy {strategy_name} exit; qty {trade.quantity}, "
                        f"net P&L INR {trade.net_pnl_paise / 100:.2f}.",
                    )
                else:
                    reason = self.decision_engine.last_reason
                    rejections.append(f"{symbol} {strategy_name} SELL: {reason}")
                    event("BLOCK", symbol, f"{strategy_name} SELL rejected: {reason}")
                continue

            if paused or symbol in entered_symbols:
                continue
            if symbol in self.decision_engine.open_positions:
                continue
            entry_blocked = item.get("entry_blocked_reason")
            if entry_blocked:
                self._evaluated_signals.add(key)
                reason = str(entry_blocked)
                rejections.append(f"{symbol} {strategy_name} BUY: {reason}")
                event("BLOCK", symbol, f"{strategy_name} BUY rejected: {reason}")
                continue
            pair = prices.get(symbol)
            if pair is None:
                continue
            self._evaluated_signals.add(key)
            signal = self._signal_from_dict(symbol, token, item)
            proposal = self.decision_engine.process_signal(
                signal, current, strategy=strategy_name,
                ask_paise=pair[1],
            )
            if proposal is None:
                reason = self.decision_engine.last_reason
                rejections.append(f"{symbol} {strategy_name} BUY: {reason}")
                event("BLOCK", symbol, f"{strategy_name} BUY rejected: {reason}")
                continue
            position = self.decision_engine.execute_proposal(proposal)
            if position is None:
                reason = self.decision_engine.last_reason
                rejections.append(f"{symbol} {strategy_name} BUY: {reason}")
                event("BLOCK", symbol, f"{strategy_name} BUY rejected: {reason}")
                continue
            fill = self.decision_engine.fills[-1]
            fills.append(fill)
            entered_symbols.add(symbol)
            event(
                "FILL", symbol,
                f"BUY {position.quantity} at INR {position.entry_price_paise / 100:.2f}; "
                f"{strategy_name}; stop INR {position.stop_paise / 100:.2f}, "
                f"target INR {position.target_paise / 100:.2f}; {fill['reason']}",
            )
            event(
                "BUY", symbol,
                f"Strategy {strategy_name} BUY; qty {position.quantity}, fee INR "
                f"{position.entry_fee_paise / 100:.2f}, signal: {position.signal_reason}",
            )

        if paused:
            event("PAUSE", "", "New entries paused; exit rules still evaluated.")
        self.observe_equity()
        return {
            "events": events,
            "fills": fills,
            "rejections": rejections,
            "open_positions": len(self.decision_engine.open_positions),
            "closed_trades": len(self.decision_engine.closed_trades),
        }

    def open_symbols(self) -> list[str]:
        return list(self.decision_engine.open_positions)

    def open_positions_count(self) -> int:
        return len(self.decision_engine.open_positions)

    def closed_trades_count(self) -> int:
        return len(self.decision_engine.closed_trades)

    def all_fills(self) -> list[dict]:
        return list(self.decision_engine.fills)

    def books_view(self) -> dict[str, DecisionEngine]:
        return {"shared": self.decision_engine}

    def _current_bids(self) -> dict[str, int]:
        bids: dict[str, int] = {}
        for symbol, quote in self.last_quotes.items():
            pair = _usable_quote(quote)
            if pair is not None:
                bids[str(symbol)] = pair[0]
        return bids

    def observe_equity(self) -> int:
        value = self.decision_engine.marked_equity_paise(self._current_bids())
        self.decision_engine.observe_equity(value)
        return value

    def observe_equities(self) -> dict[str, int]:
        return {"shared": self.observe_equity()}

    def portfolio_equities(self) -> dict[str, int]:
        return {"shared": self.decision_engine.marked_equity_paise(self._current_bids())}

    @staticmethod
    def _signal_from_dict(symbol: str, token: str, item: dict) -> Signal:
        price = item.get("entry_inr")
        stop = item.get("stop_inr")
        target = item.get("target_inr")
        return Signal(
            symbol=symbol,
            token=token,
            side=str(item.get("side", "HOLD")),
            confidence=float(item.get("confidence") or 0.0),
            entry_paise=int(round(price * 100)) if price is not None else None,
            stop_paise=int(round(stop * 100)) if stop is not None else None,
            target_paise=int(round(target * 100)) if target is not None else None,
            indicators=dict(item.get("indicators") or {}),
            reason=str(item.get("reason") or ""),
            as_of=date.fromisoformat(item["as_of"])
            if item.get("as_of") else current_trading_date(),
        )

    def last_price_for(self, symbol: str) -> Optional[int]:
        pair = _usable_quote(self.last_quotes.get(symbol))
        return pair[0] if pair is not None else None

    def equity_paise(self) -> int:
        engine = self.decision_engine
        value = engine.cash_paise
        for symbol, position in engine.open_positions.items():
            bid = self.last_price_for(symbol)
            if bid is None or bid <= 0:
                value += position.cost_basis_paise
                continue
            exit_price = engine._apply_slippage(bid, "SELL")
            notional = exit_price * position.quantity
            fee = engine._estimate_fees(symbol, "S", exit_price, position.quantity)
            value += max(0, notional - fee)
        return value

    def status(self) -> dict:
        summary = {
            "as_of": self.as_of.isoformat(),
            "session_date": self.session_date.isoformat(),
            "signal_mode": self.signal_mode,
            "strategies": list(self.signal_feed.strategies),
            "engine": self.decision_engine.status(self.session_date),
            "performance": self.decision_engine.performance_report(self.session_date),
        }
        if self.last_scan:
            summary["scan"] = {
                "as_of": self.last_scan["as_of"],
                "signal_mode": self.last_scan.get("signal_mode", self.signal_mode),
                "data_source": self.last_scan.get("data_source"),
                "universe_size": self.last_scan["universe_size"],
                "screened_count": self.last_scan["screened_count"],
                "shortlist_size": self.last_scan["shortlist_size"],
                "sampled_count": self.last_scan.get("sampled_count"),
                "evaluated_count": self.last_scan["evaluated_count"],
                "rejected_count": self.last_scan["rejected_count"],
            }
        return summary
