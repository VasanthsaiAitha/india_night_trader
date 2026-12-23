"""Live PAPER-only controller for automated strategy sessions.

This controller runs the pure ``PaperStrategySession`` decision engine from
``paper_strategy_bridge.py`` on fresh validated quotes and writes a report that
is compatible with the existing PAPER report schema and dashboard.

Safeguards
----------
* PAPER only. Never imports a broker SDK and never submits real orders.
* Signals use only complete cached minute sessions on a point-in-time date
  (latest completed NSE session before today and before the research holdout).
* Quotes must be fresh, same-date, complete and uncrossed before any simulated
  fill; rejected quotes are recorded with an explicit reason.
* Budget, position size, per-trade risk, daily loss and daily entry limits are
  enforced by the decision engine before fills. Charges use
  ``accounting.estimate_charges("MIS", ...)`` and adverse slippage.
* Both scheduled exits and the mandatory 15:05 IST MIS cutoff close open PAPER
  positions when fresh quotes are available.
* The report JSON remains compatible with ``report.ts`` and
  ``report_template.html`` while adding a ``strategy`` extension containing
  selection reasons, scored candidates, rejections, events and per-strategy
  performance.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event, RLock, Thread
from typing import Mapping, Optional, Sequence

from live_execution import IST, MIS_BROKER_CUTOFF
from market_data_cache import HistoricalCache, SESSION_CLOSE
from night_trader import ROOT, atomic_write, canonical, clock as parse_time, validate_config
from paper_session import SessionConflict
from paper_strategy_bridge import (
    ENTRY_WINDOW_END,
    ENTRY_WINDOW_START,
    PaperStrategySession,
    resolve_signal_date,
    strategy_enabled,
    validate_quote_snapshot,
    validate_strategy_config,
)

log = logging.getLogger(__name__)

USD = None  # guard against accidental currency drift; everything is INR/paise
UTC = timezone.utc
MAX_SESSION_CANDIDATES = 20
MAX_REPORTED_REJECTED = 100
MAX_REJECTIONS = 200


def _money_paise(value) -> int:
    try:
        amount = Decimal(str(value))
    except Exception as exc:
        raise ValueError("Expected a finite INR amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Expected a nonnegative finite INR amount")
    return int((amount * 100).quantize(Decimal("1")))


class StrategyPaperSessionController:
    """Browser-controlled PAPER strategy session with live quote validation."""

    def __init__(
        self,
        config,
        feed,
        output,
        *,
        browser_config=None,
        broker_quotes=None,
        cache_factory=None,
        instruments: Optional[Mapping[str, dict]] = None,
        now_fn=None,
        poll_seconds: float = 5.0,
    ):
        self.config = Path(config)
        self.feed = Path(feed)
        self.output = Path(output)
        self.pause_file = self.output / "PAUSE_ENTRIES"
        self.report = self.output / "report.json"
        self.html_report = self.output / "report.html"
        managed_files = {
            self.output, self.report, self.html_report,
            self.output / "state.sqlite3", self.pause_file,
        }
        if self.config in managed_files or self.feed in managed_files:
            raise ValueError("Choose a separate session output directory for the configured input files.")
        self.lock = RLock()
        self.worker = None
        self.stop_event = Event()
        self.state = "idle"
        self.error = None
        self.browser_config = browser_config
        self.broker_quotes = broker_quotes
        self.cache_factory = cache_factory or HistoricalCache
        self.instruments = dict(instruments) if instruments is not None else None
        self.now_fn = now_fn
        self.poll_seconds = max(0.05, float(poll_seconds))
        self._snapshot: dict = {}
        self._config: Optional[dict] = None
        self._session: Optional[PaperStrategySession] = None
        self._scan: Optional[dict] = None
        self._scan_error: Optional[str] = None
        self._events: list[dict] = []
        self._rejections: list[str] = []
        self._seen_events: set[tuple] = set()
        self._curve: list[dict] = []
        self._paused_logged = False
        self._last_at: Optional[str] = None
        self._last_health = "Strategy session has not started."
        self._last_quotes: dict[str, dict] = {}
        self._run_started_at: Optional[datetime] = None

    # --------------------------------------------------------------- clock/io
    def _now(self) -> datetime:
        if self.now_fn is not None:
            value = self.now_fn()
        else:
            value = datetime.now(IST)
        if value.tzinfo is None:
            value = value.replace(tzinfo=IST)
        return value.astimezone(IST)

    # --------------------------------------------------------------- controls
    def status(self) -> dict:
        with self.lock:
            result = {
                "enabled": True,
                "state": self.state,
                "paused": self.pause_file.exists(),
                "error": self.error,
            }
            if self._snapshot:
                capital = self._snapshot.get("capital")
                if capital:
                    result["capital"] = dict(capital)
                strategy = self._snapshot.get("strategy")
                if strategy:
                    result["strategy"] = dict(strategy)
            elif self.browser_config:
                allocated = _money_paise(self.browser_config["starting_cash_inr"])
                result["capital"] = {
                    "allocated": allocated, "reserved": 0,
                    "deployed": 0, "remaining": allocated,
                }
            return result

    def start(self):
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                raise SessionConflict("A paper session is already running or stopping.")
            if self.report.is_file():
                try:
                    previous = json.loads(self.report.read_bytes())
                    positions = previous["state"]["positions"]
                except (OSError, ValueError, KeyError, TypeError):
                    raise SessionConflict("The previous PAPER report could not be verified.") from None
                if not isinstance(positions, dict) or positions:
                    raise SessionConflict(
                        "The previous PAPER report contains unresolved positions. "
                        "Save a new setup to start a separate session and preserve that report."
                    )
            config = validate_config(json.loads(self.config.read_bytes()))
            if not strategy_enabled(config):
                raise SessionConflict(
                    "Enable strategy signals before starting an automated strategy paper session."
                )
            strategy = validate_strategy_config(config.get("strategy"))
            now = self._now()
            session = config["sessions"].get(now.date().isoformat())
            close_cutoff = min(parse_time(session["close"]), SESSION_CLOSE) if session else None
            if session is None or now.time() >= close_cutoff:
                raise SessionConflict(
                    "The config has no upcoming or open session for today's India date."
                )
            self.output.mkdir(parents=True, exist_ok=True)
            self.pause_file.unlink(missing_ok=True)
            self.stop_event = Event()
            self.state, self.error = "running", None
            self._config = config
            self._scan = None
            self._scan_error = None
            self._events = []
            self._rejections = []
            self._seen_events = set()
            self._curve = []
            self._paused_logged = False
            self._last_at = None
            self._last_health = "Strategy session starting; running point-in-time ranking and signal scan."
            self._last_quotes = {}
            self._session = None
            self._run_started_at = now
            allocated = _money_paise(config["starting_cash_inr"])
            self._snapshot = {
                "capital": {
                    "allocated": allocated, "reserved": 0,
                    "deployed": 0, "remaining": allocated,
                },
                "strategy": {
                    "signal_as_of": None,
                    "session_date": now.date().isoformat(),
                    "strategies": strategy["strategies"],
                    "scan": None,
                    "performance": None,
                    "rejections_count": 0,
                    "outcome": {
                        "status": "running",
                        "detail": "Strategy session starting.",
                    },
                },
            }
            self.worker = Thread(target=self._run, name="strategy-paper-session", daemon=True)
            try:
                self.worker.start()
            except RuntimeError:
                self.state, self.error = "failed", "Could not start the strategy paper session."
                raise
            return self.status()

    def set_paused(self, paused):
        with self.lock:
            if self.state != "running":
                raise SessionConflict("Start a paper session before changing the entry pause.")
            if paused:
                atomic_write(self.pause_file, "")
            else:
                self.pause_file.unlink(missing_ok=True)
            return self.status()

    def stop(self):
        with self.lock:
            if self.state == "running":
                self.state = "stopping"
                self.stop_event.set()
            return self.status()

    def close(self):
        self.stop()
        if self.worker is not None:
            self.worker.join(timeout=15)

    # --------------------------------------------------------------- reporting
    def _event(self, at: datetime, kind: str, symbol: str, detail: str, *, once=None):
        key = once if once is not None else None
        if key is not None:
            if key in self._seen_events:
                return
            self._seen_events.add(key)
        self._events.append({
            "at": at.astimezone(UTC).isoformat(),
            "kind": str(kind),
            "symbol": str(symbol or ""),
            "detail": str(detail),
        })

    def _add_rejection(self, text: str):
        if text and text not in self._rejections:
            self._rejections.append(text)

    def _scan_summary(self) -> Optional[dict]:
        if not self._scan:
            return None
        return {
            "as_of": self._scan.get("as_of"),
            "universe_size": self._scan.get("universe_size"),
            "screened_count": self._scan.get("screened_count"),
            "shortlist_size": self._scan.get("shortlist_size"),
            "evaluated_count": self._scan.get("evaluated_count"),
            "rejected_count": self._scan.get("rejected_count"),
        }

    def _report_scan(self) -> Optional[dict]:
        if not self._scan:
            return None
        rejected = list(self._scan.get("rejected") or [])
        by_reason: dict[str, int] = {}
        for item in rejected:
            reason = str(item.get("reason") or "Screened out")
            by_reason[reason] = by_reason.get(reason, 0) + 1
        sample = rejected[:MAX_REPORTED_REJECTED]
        return {
            "as_of": self._scan.get("as_of"),
            "data_source": self._scan.get("data_source"),
            "universe_size": self._scan.get("universe_size"),
            "screened_count": self._scan.get("screened_count"),
            "shortlist_size": self._scan.get("shortlist_size"),
            "candidate_limit": self._scan.get("candidate_limit"),
            "evaluated_count": self._scan.get("evaluated_count"),
            "rejected_count": self._scan.get("rejected_count"),
            "candidates": list(self._scan.get("candidates") or []),
            "rejected_by_reason": dict(sorted(by_reason.items())),
            "rejected_sample": sample,
            "rejected_truncated": max(0, len(rejected) - len(sample)),
            "config": self._scan.get("config"),
        }

    def _write_report(self, session: PaperStrategySession, config: dict, today,
                      outcome: tuple[str, str], last_at: Optional[str], last_health: str):
        engine = session.decision_engine
        engine_status = engine.status(today)
        performance = engine.performance_report(today)
        positions = {
            symbol: {
                "qty": position.quantity,
                "cost": position.cost_basis_paise,
                "entry_price": position.entry_price_paise,
                "strategy": position.strategy,
                "stop": position.stop_paise,
                "target": position.target_paise,
                "entry_at": position.entry_timestamp.astimezone(UTC).isoformat(),
            }
            for symbol, position in engine.open_positions.items()
        }
        state = {
            "config_hash": hashlib.sha256(canonical(config).encode()).hexdigest(),
            "cash": engine.cash_paise,
            "realized": engine.realized_pnl_paise,
            "fees": engine.fees_paid_paise,
            "positions": positions,
            "quotes": dict(self._last_quotes),
            "daily": {
                "date": today.isoformat(),
                "halted": bool(engine.daily_halted.get(today, False)),
                "entries": engine.daily_entries.get(today, 0),
                "realized": engine.daily_realized_pnl.get(today, 0),
                "reserved": engine.daily_reserved_paise.get(today, 0),
            },
            "last_at": last_at,
            "last_health": last_health,
            "session_outcome": {"status": outcome[0], "detail": outcome[1]},
        }
        strategy_extension = {
            "as_of": session.as_of.isoformat(),
            "signal_date": session.as_of.isoformat(),
            "session_date": session.session_date.isoformat(),
            "strategies": list(session.signal_feed.strategies),
            "scan": self._report_scan(),
            "scan_error": self._scan_error,
            "engine": engine_status,
            "performance": performance,
            "rejections": list(self._rejections[-MAX_REJECTIONS:]),
        }
        data = {
            "mode": "PAPER ONLY",
            "data_label": config["data_label"],
            "state": state,
            "starting_cash": engine.starting_capital_paise,
            "equity": session.equity_paise(),
            "config": config,
            "fills": list(engine.fills),
            "events": list(self._events),
            "curve": list(self._curve),
            "strategy": strategy_extension,
        }
        self.output.mkdir(parents=True, exist_ok=True)
        atomic_write(self.report, json.dumps(data, indent=2, allow_nan=False))
        template = (ROOT / "report_template.html").read_text(encoding="utf-8")
        payload = canonical(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
        atomic_write(self.html_report, template.replace("__REPORT_DATA__", payload))
        deployed = sum(position.cost_basis_paise for position in engine.open_positions.values())
        with self.lock:
            self._snapshot = {
                "capital": {
                    "allocated": engine.starting_capital_paise,
                    "reserved": 0,
                    "deployed": deployed,
                    "remaining": engine.cash_paise,
                },
                "strategy": {
                    "signal_as_of": session.as_of.isoformat(),
                    "session_date": session.session_date.isoformat(),
                    "strategies": list(session.signal_feed.strategies),
                    "scan": self._scan_summary(),
                    "scan_error": self._scan_error,
                    "performance": performance,
                    "open_positions": len(engine.open_positions),
                    "rejections_count": len(self._rejections),
                    "outcome": {"status": outcome[0], "detail": outcome[1]},
                },
            }
        return performance

    def _append_curve(self, session: PaperStrategySession, at: datetime):
        self._curve.append({
            "at": at.astimezone(UTC).isoformat(),
            "value": int(session.equity_paise()),
        })

    # --------------------------------------------------------------- scan/events
    def _actionable_symbols(self, session: PaperStrategySession) -> list[str]:
        if not self._scan:
            return []
        symbols: list[str] = []
        for candidate in self._scan.get("candidates", []):
            if candidate.get("rejection_reason"):
                continue
            if any(sig.get("side") in ("BUY", "SELL") for sig in candidate.get("signals", [])):
                symbol = candidate.get("symbol")
                if symbol and symbol not in symbols:
                    symbols.append(symbol)
        return symbols

    def _record_scan(self, scan: dict, now: datetime):
        self._scan = scan
        by_reason: dict[str, int] = {}
        for item in scan.get("rejected", []):
            reason = str(item.get("reason") or "Screened out")
            by_reason[reason] = by_reason.get(reason, 0) + 1
        for reason, count in sorted(by_reason.items()):
            detail = f"Selection rejected {count} stock(s): {reason}"
            self._event(now, "BLOCK", "", detail, once=("selection", reason))
            self._add_rejection(detail)
        for candidate in scan.get("candidates", []):
            symbol = candidate.get("symbol", "")
            rejection = candidate.get("rejection_reason")
            if rejection:
                detail = f"Signal rejected: {rejection}"
                self._event(now, "BLOCK", symbol, detail)
                self._add_rejection(f"{symbol}: {rejection}")
                continue
            signal_parts = []
            for sig in candidate.get("signals", []):
                name = sig.get("strategy") or "strategy"
                side = sig.get("side", "HOLD")
                reason = sig.get("reason", "")
                signal_parts.append(f"{name} {side}: {reason}")
            if not signal_parts and candidate.get("failures"):
                signal_parts = [f"failures: {'; '.join(candidate['failures'])}"]
            detail = (
                f"Selected rank #{candidate.get('rank')} score "
                f"{candidate.get('score')} ({candidate.get('selection_reason', '')}). "
                f"Signals: {' | '.join(signal_parts) if signal_parts else 'none'}."
            )
            self._event(now, "STRATEGY", symbol, detail)
        if self._scan_error:
            self._event(now, "BLOCK", "", self._scan_error, once=("scan_error", self._scan_error))

    def _consume_result(self, result: dict, config: dict, now: datetime, paused: bool):
        if paused and not self._paused_logged:
            self._event(now, "PAUSE", "", "New entries paused; exit rules still evaluated.")
            self._paused_logged = True
        elif not paused and self._paused_logged:
            self._event(now, "STRATEGY", "", "New entries resumed; exit rules remain active.")
            self._paused_logged = False
        for event in result.get("events", []):
            kind = event.get("kind")
            if kind == "PAUSE":
                continue
            self._event(
                now, str(kind), str(event.get("symbol") or ""),
                str(event.get("detail") or ""),
            )
        for rejection in result.get("rejections", []):
            self._add_rejection(str(rejection))

    # --------------------------------------------------------------- quotes
    def _load_instruments(self, signal_date):
        if self.instruments is not None:
            return dict(self.instruments), None
        try:
            instruments = HistoricalCache.load_nse_instruments(as_of=signal_date)
        except FileNotFoundError:
            return {}, (
                f"No dated NSE instrument master snapshot on or before {signal_date.isoformat()}; "
                "refusing to apply a later or current universe to historical signal decisions."
            )
        except (OSError, ValueError) as exc:
            return {}, f"NSE instrument master unavailable: {type(exc).__name__}: {exc}"
        return dict(instruments), None

    def _fetch_quotes(self, symbols: Sequence[str], config: dict, now: datetime):
        label = config.get("data_label")
        at = now.astimezone(UTC).isoformat()
        if label == "synthetic":
            quotes = []
            rules = config.get("rules") or {}
            candidate_prices = {
                candidate.get("symbol"): candidate.get("price_paise")
                for candidate in (self._scan or {}).get("candidates", [])
            }
            for symbol in symbols:
                ask = None
                rule = rules.get(symbol)
                if isinstance(rule, Mapping):
                    try:
                        ask = _money_paise(rule["buy_limit"])
                    except (KeyError, TypeError, ValueError):
                        ask = None
                if ask is None:
                    candidate_price = candidate_prices.get(symbol)
                    if isinstance(candidate_price, int) and candidate_price > 0:
                        ask = candidate_price
                if ask is None:
                    continue
                bid = max(1, ask - 1)
                quotes.append({
                    "symbol": symbol,
                    "timestamp": at,
                    "bid": f"{bid / 100:.2f}",
                    "ask": f"{ask / 100:.2f}",
                    "bid_size": 100,
                    "ask_size": 100,
                })
            return quotes, None
        if self.broker_quotes is None:
            return [], "Kotak quote provider is not configured."
        try:
            raw = self.broker_quotes(tuple(symbols))
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"[:300]
        return raw, None

    # --------------------------------------------------------------- worker loop
    def _run(self):
        config = self._config
        now_first = self._now()
        today = now_first.date()
        session_times = config["sessions"][today.isoformat()]
        open_time = parse_time(session_times["open"])
        close_time = min(parse_time(session_times["close"]), SESSION_CLOSE)
        entries_until = parse_time(session_times["entries_until"])
        exit_after = parse_time(session_times["exit_after"])
        strategy_cfg = validate_strategy_config(config.get("strategy"))
        signal_date = resolve_signal_date(today)
        cache = None
        session: Optional[PaperStrategySession] = None
        final_state, final_error = "stopped", None
        outcome_status, outcome_detail = "incomplete", "The session was stopped before the configured close."
        reached_close = False
        quote_needed_ever = False
        last_quote_ok_at = None
        last_health = self._last_health
        try:
            cache = self.cache_factory()
            instruments, scan_error = self._load_instruments(signal_date)
            # A later instrument universe must never be applied to a historical
            # signal date. If no point-in-time master exists, run with an empty
            # universe and record the explicit rejection instead of trading.
            self._scan_error = scan_error
            session = PaperStrategySession(
                cache,
                instruments,
                as_of=signal_date,
                session_date=today,
                strategies=strategy_cfg["strategies"],
                starting_capital_inr=Decimal(str(config["starting_cash_inr"])),
                max_candidates=MAX_SESSION_CANDIDATES,
                max_concurrent_positions=strategy_cfg["max_concurrent_positions"],
                max_daily_entries=int(config["max_entries_per_day"]),
                max_daily_loss_inr=Decimal(str(config["daily_loss_inr"])),
                max_position_size_inr=Decimal(str(config["max_position_inr"])),
                risk_per_trade_inr=Decimal(str(config["risk_per_entry_inr"])),
                slippage_bps=int(config["slippage_bps"]),
                max_quote_age_seconds=int(config["max_quote_age_seconds"]),
                entry_start=max(open_time, ENTRY_WINDOW_START),
                entry_end=min(entries_until, ENTRY_WINDOW_END),
                exit_after=min(exit_after, MIS_BROKER_CUTOFF),
                close_time=close_time,
            )
            self._session = session
            self._event(
                now_first, "STRATEGY", "",
                f"Strategy session started. Signals evaluate complete cached minute session "
                f"{signal_date.isoformat()} using {', '.join(strategy_cfg['strategies'])}. "
                f"Execution date {today.isoformat()}.",
            )
            if scan_error:
                self._event(now_first, "BLOCK", "", scan_error, once=("scan_error", scan_error))
                self._add_rejection(scan_error)
                last_health = scan_error
                self._last_health = last_health
                self._append_curve(session, now_first)
                self._write_report(
                    session, config, today, ("running", "Strategy scan unavailable."),
                    self._last_at, last_health,
                )
            else:
                scan = session.run_scan(max_candidates=MAX_SESSION_CANDIDATES)
                self._record_scan(scan, now_first)
                last_health = (
                    f"Scan complete for {signal_date.isoformat()}: "
                    f"{scan['screened_count']} screened, {scan['shortlist_size']} shortlisted, "
                    f"{scan['evaluated_count']} evaluated, {scan['rejected_count']} rejected."
                )
                self._last_health = last_health
                self._append_curve(session, now_first)
                self._write_report(
                    session, config, today, ("running", "Strategy scan complete."),
                    self._last_at, last_health,
                )

            while not self.stop_event.is_set():
                now = self._now()
                if now.date() != today or now.time() >= close_time:
                    reached_close = True
                    break
                if now.time() < open_time:
                    last_health = f"Waiting for session open at {session_times['open']} IST."
                    self._last_health = last_health
                    self._write_report(
                        session, config, today, ("running", "Waiting for the configured session open."),
                        self._last_at, last_health,
                    )
                    self.stop_event.wait(self.poll_seconds)
                    continue

                open_symbols = list(session.decision_engine.open_positions)
                needed: list[str] = []
                for symbol in [*open_symbols, *self._actionable_symbols(session)]:
                    if symbol not in needed:
                        needed.append(symbol)
                paused = self.pause_file.exists()
                if needed:
                    quote_needed_ever = True
                    raw_quotes, feed_error = self._fetch_quotes(needed, config, now)
                    if feed_error:
                        last_health = f"Quote feed unavailable: {feed_error}"
                        self._last_health = last_health
                        detail = f"Quote feed unavailable: {feed_error}"
                        self._event(now, "FEED", "", detail, once=("feed", feed_error))
                        self._add_rejection(detail)
                        self._write_report(
                            session, config, today, ("running", last_health),
                            self._last_at, last_health,
                        )
                    else:
                        valid, reasons, snapshot_errors = validate_quote_snapshot(
                            raw_quotes, needed, now,
                            max_quote_age_seconds=int(config["max_quote_age_seconds"]),
                            max_spread_bps=int(config["max_spread_bps"]),
                        )
                        for error in snapshot_errors:
                            detail = f"Quote snapshot error: {error}"
                            self._event(now, "FEED", "", detail, once=("snapshot", error))
                            self._add_rejection(detail)
                        for symbol, reason in reasons.items():
                            detail = f"Quote rejected: {reason}"
                            self._event(now, "BLOCK", symbol, detail,
                                        once=("quote", symbol, reason))
                            self._add_rejection(f"{symbol}: {detail}")
                        if valid:
                            last_quote_ok_at = now
                            self._last_at = now.astimezone(UTC).isoformat()
                            self._last_quotes = {
                                symbol: {
                                    key: value
                                    for key, value in quote.items()
                                    if key != "quote_time"
                                }
                                for symbol, quote in valid.items()
                            }
                        result = session.process_quotes(valid, now, paused=paused)
                        self._consume_result(result, config, now, paused)
                        rejected_text = ""
                        if reasons:
                            rejected_text = "; rejected " + ", ".join(
                                f"{symbol}: {reason}" for symbol, reason in reasons.items()
                            )
                        elif snapshot_errors:
                            rejected_text = "; " + "; ".join(snapshot_errors)
                        last_health = (
                            f"Accepted {len(valid)}/{len(needed)} validated quotes for "
                            f"{today.isoformat()}{rejected_text}."
                        )
                        self._last_health = last_health
                        self._append_curve(session, now)
                        self._write_report(
                            session, config, today, ("running", last_health),
                            self._last_at, last_health,
                        )
                else:
                    if self._scan_error:
                        last_health = self._scan_error
                    elif not paused:
                        last_health = (
                            f"No actionable strategy signals or open positions for "
                            f"{signal_date.isoformat()}; scan rejections recorded."
                            if self._scan
                            else "Strategy scan has not produced candidates."
                        )
                    self._last_health = last_health
                    if paused and not self._paused_logged:
                        self._event(now, "PAUSE", "", "New entries paused; exit rules still evaluated.")
                        self._paused_logged = True
                    elif not paused and self._paused_logged:
                        self._event(now, "STRATEGY", "", "New entries resumed; exit rules remain active.")
                        self._paused_logged = False
                    self._write_report(
                        session, config, today, ("running", last_health),
                        self._last_at, last_health,
                    )
                self.stop_event.wait(self.poll_seconds)

            if reached_close:
                close_dt = datetime.combine(today, close_time, IST)
                allowance = config["max_quote_age_seconds"] + max(1, int(self.poll_seconds))
                if session.decision_engine.open_positions:
                    final_state = "incomplete"
                    outcome_status = "incomplete"
                    outcome_detail = (
                        "Open PAPER position(s) remained at the configured close; "
                        "fresh exit quotes were unavailable."
                    )
                    final_error = outcome_detail
                elif self._scan_error:
                    final_state = "incomplete"
                    outcome_status = "incomplete"
                    outcome_detail = f"Strategy scan unavailable: {self._scan_error}"
                    final_error = outcome_detail
                elif quote_needed_ever and last_quote_ok_at is None:
                    final_state = "incomplete"
                    outcome_status = "incomplete"
                    outcome_detail = "No valid quotes were accepted for actionable strategy signals."
                    final_error = outcome_detail
                elif (quote_needed_ever and last_quote_ok_at is not None
                      and (close_dt - last_quote_ok_at).total_seconds() > allowance):
                    final_state = "incomplete"
                    outcome_status = "incomplete"
                    outcome_detail = "Fresh quotes stopped before the configured close."
                    final_error = outcome_detail
                else:
                    final_state = "complete"
                    outcome_status = "complete"
                    outcome_detail = (
                        "Reached the configured close; end-of-session performance report saved."
                    )
                self._event(self._now(), "STRATEGY", "", f"Session {outcome_status}: {outcome_detail}")
                last_health = outcome_detail
                self._last_health = last_health
                self._write_report(
                    session, config, today, (outcome_status, outcome_detail),
                    self._last_at, last_health,
                )
            else:
                final_state, final_error = "stopped", None
                outcome_status = "incomplete"
                outcome_detail = "The session was stopped before the configured close."
                self._event(self._now(), "STRATEGY", "", f"Session {outcome_status}: {outcome_detail}")
                last_health = outcome_detail
                self._last_health = last_health
                self._write_report(
                    session, config, today, (outcome_status, outcome_detail),
                    self._last_at, last_health,
                )
        except Exception:
            log.exception("Strategy paper session failed")
            final_state = "failed"
            final_error = "Strategy paper session failed. Check the API log."
            outcome_status, outcome_detail = "incomplete", final_error
            if session is not None:
                try:
                    self._write_report(
                        session, config, today, ("incomplete", final_error),
                        self._last_at, final_error,
                    )
                except Exception:
                    log.exception("Could not save the failed strategy paper report")
        finally:
            if cache is not None:
                close = getattr(cache, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        pass
            with self.lock:
                self.state, self.error = final_state, final_error
                if self._snapshot:
                    strategy = self._snapshot.setdefault("strategy", {})
                    strategy["outcome"] = {"status": outcome_status, "detail": outcome_detail}
