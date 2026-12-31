"""Independent PAPER strategy portfolios sharing one market-data snapshot.

Each selected strategy (opening_range / momentum / vwap) runs its own
``DecisionEngine`` book with isolated simulated cash, positions, fills, daily
entry counters, risk limits, realized P&L and drawdown. A single immutable
quote snapshot is frozen once per update and shared read-only by every book;
one scan is shared across the strategies. This module is PAPER-only: it never
imports a broker SDK, never submits orders and never fabricates prices.

Independent books may hold the same symbol at the same time; each book's size,
limits and exit rules are applied only to that book. Portfolio metrics are
reported separately and are never pooled into one virtual account.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal
from types import MappingProxyType
from typing import Mapping, Optional, Sequence

from backend.core.market_time import IST, MIS_BROKER_CUTOFF
from backend.execution.paper.independent import (
    PortfolioSettings,
    resolve_portfolios,
)
from backend.execution.paper.strategy_bridge import (
    DEFAULT_MAX_CANDLE_AGE_SECONDS,
    DEFAULT_SIGNAL_MODE,
    ENTRY_WINDOW_END,
    ENTRY_WINDOW_START,
    DecisionEngine,
    PaperStrategySession,
    StrategySignalFeed,
    _money_paise,
    _usable_quote,
)
from backend.market_data.cache import HistoricalCache, SESSION_CLOSE


def _freeze_quotes(
    quotes: Mapping[str, Mapping[str, object]],
) -> Mapping[str, Mapping[str, object]]:
    """Create one immutable validated snapshot shared by every portfolio book."""
    source = quotes if isinstance(quotes, Mapping) else {}
    return MappingProxyType({
        str(symbol): MappingProxyType(dict(quote))
        for symbol, quote in source.items()
        if isinstance(quote, Mapping)
    })


def _bid_map(snapshot: Mapping[str, Mapping[str, object]]) -> dict[str, int]:
    bids: dict[str, int] = {}
    for symbol, quote in snapshot.items():
        pair = _usable_quote(quote)
        if pair is not None:
            bids[str(symbol)] = pair[0]
    return bids


class IndependentPaperSession:
    """Coordinator for isolated per-strategy PAPER portfolios."""

    evaluation_mode = "independent"

    def __init__(
        self,
        cache: HistoricalCache,
        instruments: Mapping[str, dict],
        *,
        as_of: Optional[date] = None,
        session_date: Optional[date] = None,
        strategies: Optional[Sequence[str]] = None,
        max_candidates: int = 20,
        lookback_days: int = 90,
        ranking_config: Optional[Mapping[str, object]] = None,
        signal_mode: str = DEFAULT_SIGNAL_MODE,
        live_candles=None,
        live_symbols: Optional[Sequence[str]] = None,
        max_candle_age_seconds: int = DEFAULT_MAX_CANDLE_AGE_SECONDS,
        portfolio_settings: Optional[Mapping[str, PortfolioSettings]] = None,
        slippage_bps: int = 5,
        max_quote_age_seconds: int = 60,
        entry_start: time = ENTRY_WINDOW_START,
        entry_end: time = ENTRY_WINDOW_END,
        exit_after: time = MIS_BROKER_CUTOFF,
        advance_exit_start: Optional[time] = None,
        close_time: time = SESSION_CLOSE,
    ):
        self.as_of = as_of or date.today()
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
        names = list(self.signal_feed.strategies)
        resolved = dict(portfolio_settings or resolve_portfolios(names))
        missing = [name for name in names if name not in resolved]
        if missing:
            raise ValueError(
                "Missing portfolio settings for independent strategy: "
                + ", ".join(missing)
            )
        self.portfolio_settings = {name: resolved[name] for name in names}
        self.books: dict[str, DecisionEngine] = {}
        for name in names:
            settings = self.portfolio_settings[name]
            self.books[name] = DecisionEngine(
                self.signal_feed,
                starting_capital_inr=settings.starting_capital_inr,
                max_concurrent_positions=settings.max_concurrent_positions,
                max_daily_entries=settings.max_entries_per_day,
                max_daily_loss_inr=settings.daily_loss_inr,
                max_position_size_inr=settings.max_position_inr,
                risk_per_trade_inr=settings.risk_per_entry_inr,
                slippage_bps=slippage_bps,
                max_quote_age_seconds=max_quote_age_seconds,
                entry_start=entry_start,
                entry_end=entry_end,
                exit_after=exit_after,
                advance_exit_start=advance_exit_start,
                close_time=close_time,
                session_date=self.session_date,
            )
        self.max_candidates = int(max_candidates)
        self.last_scan: Optional[dict] = None
        self.last_quotes: Mapping[str, Mapping[str, object]] = MappingProxyType({})
        self._evaluated_signals: set[tuple] = set()
        self.observe_evaluation = None
        self._scan_generation = 0

    # --------------------------------------------------------------- scan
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

    # --------------------------------------------------------------- trading
    @staticmethod
    def _signal_from_dict(symbol: str, token: str, item: dict):
        return PaperStrategySession._signal_from_dict(symbol, token, item)

    def _event(self, events: list[dict], current: datetime, kind: str,
               symbol: str, detail: str, strategy: str):
        events.append({
            "at": current.isoformat(),
            "kind": kind,
            "symbol": symbol,
            "detail": detail,
            "strategy": strategy,
        })

    def process_quotes(
        self,
        quotes: Mapping[str, Mapping[str, object]],
        now: datetime,
        *,
        paused: bool = False,
    ) -> dict:
        if now.tzinfo is None:
            raise ValueError("Session clock must be timezone-aware")
        current = now.astimezone(IST)
        snapshot = _freeze_quotes(quotes)
        self.last_quotes = snapshot
        prices: dict[str, tuple[int, int]] = {}
        for symbol, quote in snapshot.items():
            pair = _usable_quote(quote)
            if pair is not None:
                prices[symbol] = pair
        bids = {symbol: pair[0] for symbol, pair in prices.items()}
        events: list[dict] = []
        fills: list[dict] = []
        rejections: list[str] = []
        entered_by_strategy: dict[str, set[str]] = {
            name: set() for name in self.books
        }

        for strategy_name, engine in self.books.items():
            # 1. Exit checks (stop / target / scheduled / MIS cutoff) use bids.
            first_exit_fill = len(engine.fills)
            exits = engine.check_exits(bids, current)
            for trade, fill in zip(exits, engine.fills[first_exit_fill:], strict=True):
                fill["portfolio"] = strategy_name
                fills.append(fill)
                self._event(
                    events, current, "FILL", trade.symbol,
                    f"SELL {trade.quantity} at INR {trade.exit_price_paise / 100:.2f}; "
                    f"{trade.exit_reason}; net P&L INR {trade.net_pnl_paise / 100:.2f}; "
                    f"{fill['reason']}",
                    strategy_name,
                )
                self._event(
                    events, current, "SELL", trade.symbol,
                    f"{trade.exit_reason} exit via {trade.strategy} "
                    f"[{strategy_name} portfolio]; qty {trade.quantity}, "
                    f"net P&L INR {trade.net_pnl_paise / 100:.2f}.",
                    strategy_name,
                )

            # 2. Strategy SELL exits then BUY entries for this book only.
            actionable = []
            for symbol, token, item in self._iter_signals():
                if str(item.get("strategy") or "") != strategy_name:
                    continue
                side = item.get("side", "HOLD")
                if side not in ("BUY", "SELL"):
                    continue
                key = (self._scan_generation, symbol, strategy_name, side)
                if key in self._evaluated_signals:
                    continue
                actionable.append((symbol, token, item, key))
            actionable.sort(key=lambda row: (
                0 if row[2].get("side") == "SELL" else 1,
                -float(row[2].get("confidence") or 0),
                str(row[2].get("strategy") or ""),
                row[0],
            ))
            entered = entered_by_strategy[strategy_name]
            for symbol, token, item, key in actionable:
                side = item["side"]
                pair = prices.get(symbol)
                if pair is None:
                    continue
                if self.observe_evaluation is not None:
                    self.observe_evaluation(current, symbol, token, strategy_name, side, snapshot[symbol])
                if side == "SELL":
                    if symbol not in engine.open_positions:
                        if key not in self._evaluated_signals:
                            self._evaluated_signals.add(key)
                            reason = (
                                "No open PAPER position in this "
                                f"{strategy_name} portfolio (long-only)."
                            )
                            rejections.append(f"{symbol} {strategy_name} SELL: {reason}")
                            self._event(events, current, "BLOCK", symbol,
                                        f"{strategy_name} SELL rejected: {reason}",
                                        strategy_name)
                        continue
                    if symbol in entered:
                        continue
                    self._evaluated_signals.add(key)
                    signal = self._signal_from_dict(symbol, token, item)
                    proposal = engine.process_signal(
                        signal, current, strategy=strategy_name,
                        bid_paise=pair[0],
                    )
                    if proposal is None:
                        reason = engine.last_reason
                        rejections.append(f"{symbol} {strategy_name} SELL: {reason}")
                        self._event(events, current, "BLOCK", symbol,
                                    f"{strategy_name} SELL rejected: {reason}",
                                    strategy_name)
                        continue
                    outcome = engine.execute_proposal(proposal)
                    if outcome is not None:
                        trade = outcome
                        fill = engine.fills[-1]
                        fill["portfolio"] = strategy_name
                        fills.append(fill)
                        entered.add(symbol)
                        self._event(
                            events, current, "FILL", symbol,
                            f"SELL {trade.quantity} at INR {trade.exit_price_paise / 100:.2f}; "
                            f"strategy_exit [{strategy_name} portfolio]; net P&L INR "
                            f"{trade.net_pnl_paise / 100:.2f}; {fill['reason']}",
                            strategy_name,
                        )
                        self._event(
                            events, current, "SELL", symbol,
                            f"Strategy {strategy_name} exit; qty {trade.quantity}, "
                            f"net P&L INR {trade.net_pnl_paise / 100:.2f}.",
                            strategy_name,
                        )
                    else:
                        reason = engine.last_reason
                        rejections.append(f"{symbol} {strategy_name} SELL: {reason}")
                        self._event(events, current, "BLOCK", symbol,
                                    f"{strategy_name} SELL rejected: {reason}",
                                    strategy_name)
                    continue

                if paused or symbol in entered:
                    continue
                if symbol in engine.open_positions:
                    continue
                entry_blocked = item.get("entry_blocked_reason")
                if entry_blocked:
                    self._evaluated_signals.add(key)
                    reason = str(entry_blocked)
                    rejections.append(f"{symbol} {strategy_name} BUY: {reason}")
                    self._event(events, current, "BLOCK", symbol,
                                f"{strategy_name} BUY rejected: {reason}",
                                strategy_name)
                    continue
                self._evaluated_signals.add(key)
                signal = self._signal_from_dict(symbol, token, item)
                proposal = engine.process_signal(
                    signal, current, strategy=strategy_name,
                    ask_paise=pair[1],
                )
                if proposal is None:
                    reason = engine.last_reason
                    rejections.append(f"{symbol} {strategy_name} BUY: {reason}")
                    self._event(events, current, "BLOCK", symbol,
                                f"{strategy_name} BUY rejected: {reason}",
                                strategy_name)
                    continue
                position = engine.execute_proposal(proposal)
                if position is None:
                    reason = engine.last_reason
                    rejections.append(f"{symbol} {strategy_name} BUY: {reason}")
                    self._event(events, current, "BLOCK", symbol,
                                f"{strategy_name} BUY rejected: {reason}",
                                strategy_name)
                    continue
                fill = engine.fills[-1]
                fill["portfolio"] = strategy_name
                fills.append(fill)
                entered.add(symbol)
                self._event(
                    events, current, "FILL", symbol,
                    f"BUY {position.quantity} at INR {position.entry_price_paise / 100:.2f}; "
                    f"{strategy_name} portfolio; stop INR {position.stop_paise / 100:.2f}, "
                    f"target INR {position.target_paise / 100:.2f}; {fill['reason']}",
                    strategy_name,
                )
                self._event(
                    events, current, "BUY", symbol,
                    f"Strategy {strategy_name} BUY; qty {position.quantity}, fee INR "
                    f"{position.entry_fee_paise / 100:.2f}, signal: {position.signal_reason}",
                    strategy_name,
                )

            self.observe_equity(strategy_name, bids)

        if paused:
            events.append({
                "at": current.isoformat(), "kind": "PAUSE", "symbol": "",
                "detail": "New entries paused; exit rules still evaluated.",
                "strategy": "",
            })
        return {
            "events": events,
            "fills": fills,
            "rejections": rejections,
            "open_positions": self.open_positions_count(),
            "closed_trades": self.closed_trades_count(),
            "evaluation_mode": "independent",
        }

    # --------------------------------------------------------------- state
    def books_view(self) -> dict[str, DecisionEngine]:
        return dict(self.books)

    def all_fills(self) -> list[dict]:
        rows: list[dict] = []
        for name, engine in self.books.items():
            for fill in engine.fills:
                item = dict(fill)
                item.setdefault("strategy", name)
                item["portfolio"] = name
                rows.append(item)
        rows.sort(key=lambda item: str(item.get("at") or ""))
        return rows

    def open_positions_by_portfolio(self) -> dict[str, dict]:
        return {
            name: dict(engine.open_positions)
            for name, engine in self.books.items()
        }

    def open_symbols(self) -> list[str]:
        seen: list[str] = []
        for engine in self.books.values():
            for symbol in engine.open_positions:
                if symbol not in seen:
                    seen.append(symbol)
        return seen

    def open_positions_count(self) -> int:
        return sum(len(engine.open_positions) for engine in self.books.values())

    def closed_trades_count(self) -> int:
        return sum(len(engine.closed_trades) for engine in self.books.values())

    def all_closed_trades(self):
        trades = []
        for name, engine in self.books.items():
            for trade in engine.closed_trades:
                trades.append((name, trade))
        return trades

    def observe_equity(self, strategy_name: str, bids: Optional[Mapping[str, int]] = None) -> int:
        engine = self.books[strategy_name]
        if bids is None:
            bids = _bid_map(self.last_quotes)
        value = engine.marked_equity_paise(bids)
        engine.observe_equity(value)
        return value

    def observe_equities(self) -> dict[str, int]:
        bids = _bid_map(self.last_quotes)
        return {
            name: self.observe_equity(name, bids)
            for name in self.books
        }

    def portfolio_equities(self) -> dict[str, int]:
        bids = _bid_map(self.last_quotes)
        return {
            name: engine.marked_equity_paise(bids)
            for name, engine in self.books.items()
        }

    def last_price_for(self, symbol: str) -> Optional[int]:
        pair = _usable_quote(self.last_quotes.get(symbol))
        return pair[0] if pair is not None else None

    def equity_paise(self) -> int:
        """Display-only sum of isolated portfolio equities.

        This aggregate is never used as a trading account: each portfolio's
        decisions use only its own ``DecisionEngine`` cash and limits.
        """
        return sum(self.portfolio_equities().values())

    def portfolio_snapshots(self) -> dict[str, dict]:
        equities = self.portfolio_equities()
        result: dict[str, dict] = {}
        for name, engine in self.books.items():
            settings = self.portfolio_settings[name]
            result[name] = {
                "strategy": name,
                "settings": settings.to_dict(),
                "starting_capital_paise": engine.starting_capital_paise,
                "cash_paise": engine.cash_paise,
                "realized_pnl_paise": engine.realized_pnl_paise,
                "fees_paid_paise": engine.fees_paid_paise,
                "unrealized_pnl_paise": engine.unrealized_pnl_paise(
                    _bid_map(self.last_quotes)
                ),
                "equity_paise": equities.get(name, engine.cash_paise),
                "peak_equity_paise": engine.peak_equity_paise,
                "max_drawdown_paise": engine.max_drawdown_paise,
                "status": engine.status(self.session_date),
                "performance": engine.performance_report(self.session_date),
                "open_positions": dict(engine.open_positions),
                "closed_trades": list(engine.closed_trades),
                "fills": [dict(fill) for fill in engine.fills],
            }
        return result

    def status(self) -> dict:
        summary = {
            "as_of": self.as_of.isoformat(),
            "session_date": self.session_date.isoformat(),
            "signal_mode": self.signal_mode,
            "evaluation_mode": "independent",
            "strategies": list(self.signal_feed.strategies),
            "portfolios": {
                name: {
                    "settings": self.portfolio_settings[name].to_dict(),
                    "engine": snapshot["status"],
                    "performance": snapshot["performance"],
                }
                for name, snapshot in self.portfolio_snapshots().items()
            },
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
