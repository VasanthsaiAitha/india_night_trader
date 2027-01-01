"""Live PAPER-only controller for automated strategy sessions.

This controller runs the pure ``PaperStrategySession`` decision engine from
``paper_strategy_bridge.py`` on fresh validated quotes and writes a report that
is compatible with the existing PAPER report schema and dashboard.

Safeguards
----------
* PAPER only. Never imports an order SDK and never submits real orders.
* ``strategy.signal_mode`` defaults to ``historical``: signals use only
  complete cached minute sessions on a point-in-time date (latest completed
  NSE session before today and before the research holdout).
* ``strategy.signal_mode = "live"`` is an explicit prospective live PAPER
  validation mode: signals evaluate today's read-only consumer-key Kotak
  1-minute bars and read-only quotes without writing historical cache rows,
  touching the holdout or depending on a signed-in/order session.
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
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from threading import Event, RLock, Thread
from time import perf_counter, process_time
from typing import Mapping, Optional, Sequence

from backend.analytics.entry_validation_shadow import EntryValidationShadow
from backend.analytics.strategy_research import compare_portfolios, compute_metrics
from backend.core.market_time import IST, MIS_BROKER_CUTOFF, timestamp
from backend.market_data.recorder import MarketDataRecorder, RecordingConfig
from backend.core.process_metrics import memory_sample
from backend.market_data.live_feed import (
    LIVE_MINUTE_SOURCE,
    LIVE_QUOTE_SOURCE,
    KotakReadOnlyMarketData,
    LiveMarketDataError,
)
from backend.market_data.cache import HistoricalCache, SESSION_CLOSE
from backend.market_data.quote_sources import PaperQuoteSource, SyntheticPaperQuotes
from backend.core.file_io import atomic_write, canonical
from backend.core.paths import ROOT
from backend.execution.paper.checkpoint import PaperCheckpoint, restore_books, save_books
from backend.execution.paper.configuration import clock as parse_time, validate_config
from backend.execution.paper.independent import resolve_portfolios
from backend.execution.paper.independent_session import IndependentPaperSession
from backend.reporting.paper import LatestHtmlWriter, publish_paper_report
from backend.execution.paper.session import SessionConflict
from backend.execution.paper.strategy_bridge import (
    DEFAULT_MAX_CANDLE_AGE_SECONDS,
    ENTRY_WINDOW_END,
    ENTRY_WINDOW_START,
    ClosedPaperTrade,
    OpenPaperPosition,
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
_RECOVERY_EVIDENCE = (
    "_events", "_rejections", "_curve", "_portfolio_curve", "_observed_signals",
    "_live_bars_seen", "_live_symbol_evidence", "_strategy_observations",
    "_live_bars_observed", "_last_at", "_last_quote_ok_at", "_quote_source",
)


def config_hash(config) -> str:
    return hashlib.sha256(canonical(config).encode()).hexdigest()


def _money_paise(value) -> int:
    try:
        amount = Decimal(str(value))
    except Exception as exc:
        raise ValueError("Expected a finite INR amount") from exc
    if not amount.is_finite() or amount < 0:
        raise ValueError("Expected a nonnegative finite INR amount")
    return int((amount * 100).quantize(Decimal("1")))


def _trade_timestamp(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value if value.tzinfo is not None else value.replace(tzinfo=IST)
        return parsed.astimezone(UTC).isoformat()
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return text
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC)
    return parsed.isoformat()


def _trade_dict(trade) -> dict:
    if isinstance(trade, ClosedPaperTrade):
        return {
            "symbol": trade.symbol,
            "token": trade.token,
            "strategy": trade.strategy,
            "side": trade.side,
            "quantity": trade.quantity,
            "entry_price_paise": trade.entry_price_paise,
            "exit_price_paise": trade.exit_price_paise,
            "entry_date": trade.entry_date.isoformat(),
            "exit_date": trade.exit_date.isoformat(),
            "entry_fee_paise": trade.entry_fee_paise,
            "exit_fee_paise": trade.exit_fee_paise,
            "gross_pnl_paise": trade.gross_pnl_paise,
            "net_pnl_paise": trade.net_pnl_paise,
            "exit_reason": trade.exit_reason,
            "signal_confidence": trade.signal_confidence,
            "entry_at": _trade_timestamp(trade.entry_at),
            "exit_at": _trade_timestamp(trade.exit_at),
            "planned_risk_paise": trade.planned_risk_paise,
        }
    row = dict(trade)
    for key in ("entry_at", "exit_at"):
        if key in row:
            row[key] = _trade_timestamp(row[key])
    return row


def _bids_from_quotes(quotes) -> dict[str, int]:
    bids: dict[str, int] = {}
    for symbol, quote in (quotes or {}).items():
        if not isinstance(quote, Mapping):
            continue
        raw = quote.get("bid_paise", quote.get("bid"))
        if isinstance(raw, Mapping) or isinstance(raw, bool):
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            bids[str(symbol)] = value
    return bids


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
        live_market_data=None,
        cache_factory=None,
        instruments: Optional[Mapping[str, dict]] = None,
        now_fn=None,
        poll_seconds: float = 5.0,
        live_scan_seconds: float = 60.0,
        research_journal=None,
        background_live_scans: Optional[bool] = None,
        exit_buffer_seconds: int = 30,
        market_stream=None,
        offline_quotes: Optional[PaperQuoteSource] = None,
        entry_validation_shadow: Optional[bool] = None,
    ):
        self.config = Path(config)
        self.feed = Path(feed)
        self.output = Path(output)
        self.research_journal = research_journal
        self._shadow_enabled = (
            os.getenv("NIGHT_TRADER_PAPER_ENTRY_SHADOW") == "1"
            if entry_validation_shadow is None else entry_validation_shadow
        )
        self._entry_shadow = None
        self.checkpoint = PaperCheckpoint(self.output)
        self._recovery = None
        self.pause_file = self.output / "PAUSE_ENTRIES"
        self.report = self.output / "report.json"
        self.html_report = self.output / "report.html"
        managed_files = {
            self.output, self.report, self.html_report,
            self.output / "state.sqlite3", self.pause_file,
            self.checkpoint.path, self.checkpoint.owner_path,
        }
        if self.config in managed_files or self.feed in managed_files:
            raise ValueError("Choose a separate session output directory for the configured input files.")
        self.lock = RLock()
        self.worker = None
        self.stop_event = Event()
        self.state = "idle"
        self._recorder = None
        self.error = None
        self.browser_config = browser_config
        self.broker_quotes = broker_quotes
        self.live_market_data = live_market_data
        self.market_stream = market_stream
        self.offline_quotes = offline_quotes
        self._stream_fallback = False
        self.background_live_scans = background_live_scans
        self._html_writer = None
        self._write_timings = {}
        self.exit_buffer_seconds = int(exit_buffer_seconds)
        if not 0 <= self.exit_buffer_seconds <= 120:
            raise ValueError("Exit buffer must be between 0 and 120 seconds.")
        self.cache_factory = cache_factory or HistoricalCache
        self.instruments = dict(instruments) if instruments is not None else None
        self.now_fn = now_fn
        self.poll_seconds = max(0.05, float(poll_seconds))
        self.live_scan_seconds = max(0.05, float(live_scan_seconds))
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
        self._signal_mode = "historical"
        self._quote_source = "unset"
        self._instruments: dict = {}
        self._live_provider = None
        self._observed_signals: dict[str, dict] = {}
        self._evaluated_strategies: set[str] = set()
        self._live_bars_seen: dict[str, int] = {}
        self._last_quote_ok_at: Optional[str] = None
        self._last_checkpoint_at = None
        self._last_research_write_at = None
        self._last_report_at = None
        self._last_evaluation_at = None
        self._research_write_failures = 0
        self._research_write_failed = False
        self._reset_feed_health()
        self._live_symbol_evidence: dict[str, dict] = {}
        self._strategy_observations: dict[str, dict] = {}
        self._live_bars_observed = 0
        self._evaluation_mode = "shared"
        self._portfolio_settings: dict[str, dict] = {}
        self._portfolio_curve: dict[str, list[dict]] = {}
        self._session_id: Optional[str] = None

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
            result["system_health"] = self._system_health()
            if self._recorder is not None:
                result["recording"] = self._recorder.stats
            if not self._snapshot and self.browser_config:
                allocated = _money_paise(self.browser_config["starting_cash_inr"])
                result["capital"] = {
                    "allocated": allocated, "reserved": 0,
                    "deployed": 0, "remaining": allocated,
                }
            return result

    def _reset_feed_health(self):
        self._quote_batches_attempted = 0
        self._quote_batches_accepted = 0
        self._quotes_expected = False
        self._quote_symbol_requests = 0
        self._quote_symbol_acceptances = 0
        self._feed_failures = 0
        self._consecutive_feed_failures = 0
        self._feed_recoveries = 0
        self._recovered_at = None
        self._interrupted_at = None
        self._interruption_seconds = 0.0
        self._max_accepted_quote_age = None
        self._max_accepted_quote_gap = None
        self._last_quote_monotonic = None
        self._quote_processing_ms = None
        self._max_poll_wake_delay_ms = None
        self._positions_awaiting_quotes = []
        self._max_first_quote_candle_age = None
        self._last_sampled_scan = 0
        self._scan_count = 0
        self._recent_feed_events = []
        self._process_health = {}
        self._process_sample = None

    def _sample_process_health(self, *, final=False):
        wall, cpu = perf_counter(), process_time()
        previous = self._process_sample
        if previous and wall - previous[0] < 30 and not final:
            return
        self._process_sample = (wall, cpu)
        try:
            memory = memory_sample()
        except (ImportError, OSError):
            memory = {}
        self._process_health = {
            "cpu_percent": round(100 * (cpu - previous[1]) / (wall - previous[0]), 1)
            if previous and wall > previous[0] else None,
            "memory_bytes": memory.get("working_set_bytes"),
            "peak_memory_bytes": memory.get("peak_working_set_bytes", memory.get("peak_rss_bytes")),
        }

    def _note_quote_batch(self, now, valid, *, requested, failed=False):
        self._quote_batches_attempted += 1
        self._quote_symbol_requests += requested
        self._quote_symbol_acceptances += len(valid)
        self._feed_failures += int(failed)
        if not valid:
            self._consecutive_feed_failures += 1
            if self._interrupted_at is None:
                self._interrupted_at = now
                self._record_feed_health_event(now, "WARNING", "A requested batch yielded no accepted quotes.")
            return
        self._quote_batches_accepted += 1
        received = perf_counter()
        if self._last_quote_monotonic is not None:
            gap = received - self._last_quote_monotonic
            self._max_accepted_quote_gap = max(self._max_accepted_quote_gap or 0, gap)
        self._last_quote_monotonic = received
        if self._scan_count > self._last_sampled_scan:
            self._last_sampled_scan = self._scan_count
            for item in (self._scan or {}).get("candidates", []):
                bar = (item.get("provenance") or {}).get("last_bar_at")
                try:
                    completed = timestamp(bar) + timedelta(minutes=1)
                except ValueError:
                    continue
                age = (now - completed).total_seconds()
                self._max_first_quote_candle_age = max(self._max_first_quote_candle_age or 0, age)
        self._consecutive_feed_failures = 0
        if self._interrupted_at is not None:
            self._feed_recoveries += 1
            self._recovered_at = now
            self._interruption_seconds += (now - self._interrupted_at).total_seconds()
            self._interrupted_at = None
            self._record_feed_health_event(now, "INFO", "The PAPER worker accepted quotes again.")
        self._max_accepted_quote_age = max(
            self._max_accepted_quote_age or 0,
            max((now - quote["quote_time"]).total_seconds() for quote in valid.values()),
        )

    def _record_feed_health_event(self, now, level, message):
        self._recent_feed_events.append({"at": now.isoformat(), "level": level, "message": message})
        del self._recent_feed_events[:-12]

    def _operational_metrics(self, now, outcome, positions):
        started = self._run_started_at
        interrupted = self._interrupted_at
        pacing = self._pacing_health()
        spacing_fn = getattr(self._live_provider, "request_spacing", None)
        spacing = spacing_fn() if callable(spacing_fn) else {}
        return {
            "counter_scope": "current_worker",
            "started_at": started.isoformat() if started else None,
            "ended_at": now.isoformat() if outcome != "running" else None,
            "runtime_seconds": max(0, (now - started).total_seconds()) if started else None,
            "quote_batches_attempted": self._quote_batches_attempted,
            "quote_batches_with_accepted_data": self._quote_batches_accepted,
            "quote_batch_availability_pct": (
                100 * self._quote_batches_accepted / self._quote_batches_attempted
                if self._quote_batches_attempted else None
            ),
            "requested_quote_coverage_pct": (
                100 * self._quote_symbol_acceptances / self._quote_symbol_requests
                if self._quote_symbol_requests else None
            ),
            "max_accepted_quote_age_seconds": self._max_accepted_quote_age,
            "max_accepted_quote_gap_seconds": self._max_accepted_quote_gap,
            "max_candle_age_at_first_accepted_quote_seconds": self._max_first_quote_candle_age,
            "feed_interruption_seconds": self._interruption_seconds + (
                max(0, (now - interrupted).total_seconds()) if interrupted else 0
            ),
            "quote_provider_failures": self._feed_failures,
            "consecutive_feed_failures": self._consecutive_feed_failures,
            "feed_recoveries": self._feed_recoveries,
            "strategy_scans": self._scan_count,
            "database_write_failures": self._research_write_failures,
            "open_simulated_positions": positions,
            "completion_status": outcome,
            "rate_limit_occurrences": pacing.get("rate_limit_occurrences"),
            **spacing,
            "candle_http_failures": pacing.get("candle_http_failures"),
            "recent_feed_events": list(self._recent_feed_events),
            "peak_process_memory_bytes": self._process_health.get("peak_memory_bytes"),
        }

    def _pacing_health(self):
        status = getattr(self._live_provider, "pacing_status", None)
        return status() if callable(status) else {}

    def _system_health(self) -> dict:
        now = self._now()
        config = getattr(self, "_config", None) or {}
        schedule = config.get("sessions", {}).get(now.date().isoformat(), {})
        waiting = bool(schedule and now.time() < parse_time(schedule["open"]))
        recorded = (self._snapshot or {}).get("strategy", {})
        positions = recorded.get("open_positions")
        accepted = self._last_quote_ok_at
        pacing = self._pacing_health()
        last_candle = max((
            row["provenance"]["last_bar_at"]
            for row in self._live_symbol_evidence.copy().values()
            if isinstance(row["provenance"].get("last_bar_at"), str)
        ), default=None)
        age = max(0, (now - datetime.fromisoformat(accepted)).total_seconds()) if accepted else None
        sqlite_state = "AVAILABLE" if self._last_research_write_at else "UNAVAILABLE"
        if self._research_write_failed:
            sqlite_state = "LATEST WRITE FAILED"
        if self.state == "complete":
            status, message = "COMPLETED", "The PAPER session reached its recorded completion."
        elif self.state == "incomplete":
            status, message = "INCOMPLETE", "Review the PAPER outcome and any unresolved positions."
        elif self.state in ("failed", "error"):
            status, message = "CRITICAL", "Review the backend and inspect the PAPER checkpoint."
        elif self.state != "running" or waiting:
            status, message = "HEALTHY", "Waiting for a PAPER session or the configured opening time."
        elif pacing.get("cooldown_seconds_remaining", 0) > 0:
            status, message = "DEGRADED", "The quote and candle scheduler is waiting out a broker cooldown."
        elif self._scan_error or self._research_write_failed:
            status, message = "DEGRADED", "Review strategy data or the local research database."
        elif not self._quotes_expected:
            status, message = "HEALTHY", "Waiting for a scan or symbols that require quotes."
        elif self._consecutive_feed_failures >= 3:
            status, message = "DISCONNECTED", "Repeated quote batches yielded no usable data. Check the quote feed."
        elif age is not None and age > config.get("max_quote_age_seconds", 60):
            status, message = "STALE", "No quote has been accepted recently. Check feed coverage and pacing."
        elif not accepted:
            status, message = "DEGRADED", "Waiting for the first accepted PAPER quote."
        elif self._recovered_at and (now - self._recovered_at).total_seconds() <= self.poll_seconds:
            status, message = "RECOVERING", "The feed resumed. Check that fresh quotes continue to arrive."
        else:
            status, message = "HEALTHY", "The PAPER worker has accepted recent quotes."
        cutoff = datetime.combine(
            now.date(), min(parse_time(schedule["exit_after"]), MIS_BROKER_CUTOFF), IST,
        ) if schedule else None
        return {
            "status": status, "message": message, "session_state": self.state,
            "session_id": recorded.get("session_id"), "open_positions": positions,
            "portfolios": list(recorded.get("portfolios") or {}),
            "last_accepted_quote_at": accepted, "seconds_since_accepted_quote": age,
            "last_completed_candle_bar_at": last_candle,
            "last_checkpoint_at": self._last_checkpoint_at,
            "last_strategy_evaluation_at": self._last_evaluation_at,
            "last_report_at": self._last_report_at,
            "last_database_write_at": self._last_research_write_at,
            "sqlite_status": sqlite_state, "database_write_failures": self._research_write_failures,
            "worker_active": self.worker is not None and self.worker.is_alive(),
            "cutoff_at": cutoff.isoformat() if cutoff else None,
            "seconds_until_cutoff": max(0, (cutoff - now).total_seconds()) if cutoff else None,
            "feed_recoveries": self._feed_recoveries,
            "consecutive_feed_failures": self._consecutive_feed_failures,
            "rate_limit": pacing,
            "market_data_source": self._quote_source,
            "stream": self.market_stream.health() if self.market_stream is not None else None,
            "rest_fallback_active": self._stream_fallback,
            "rest_requests_started": getattr(self._live_provider, "requests_started", None),
            "rest_spacing": self._live_provider.request_spacing()
            if callable(getattr(self._live_provider, "request_spacing", None)) else {},
            "maximum_quote_gap_seconds": self._max_accepted_quote_gap,
            "quote_processing_ms": self._quote_processing_ms,
            "last_write_timings": dict(self._write_timings),
            "max_poll_wake_delay_ms": self._max_poll_wake_delay_ms,
            "positions_awaiting_quotes": list(self._positions_awaiting_quotes),
            "recent_feed_events": list(self._recent_feed_events),
            "process": dict(self._process_health),
        }

    def _load_checkpoint(self, config, now):
        try:
            saved = self.checkpoint.read()
            if saved is not None:
                day = datetime.fromisoformat(saved["started_at"]).astimezone(IST).date()
                has_positions = any(book["positions"] for book in saved["books"].values())
                if day == now.date():
                    if saved["config_hash"] != config_hash(config):
                        raise SessionConflict("PAPER recovery requires the original session configuration.")
                    return saved
                if has_positions:
                    raise SessionConflict("The PAPER checkpoint contains unresolved positions from a previous date.")
                if day > now.date():
                    raise SessionConflict("The PAPER checkpoint is dated after today's session.")
                return None
            if self.report.is_file():
                previous = json.loads(self.report.read_bytes())
                positions = previous["state"]["positions"]
                if not isinstance(positions, dict) or positions:
                    raise SessionConflict(
                        "The previous PAPER report contains unresolved positions without a recovery checkpoint."
                    )
                if (previous.get("fills") and
                        previous.get("strategy", {}).get("session_date") == now.date().isoformat()):
                    raise SessionConflict("The previous PAPER session has fills but no recovery checkpoint.")
        except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error):
            raise SessionConflict("The previous PAPER report or checkpoint could not be verified.") from None
        return None

    def start(self):
        with self.lock:
            if self.worker is not None and self.worker.is_alive():
                raise SessionConflict("A paper session is already running or stopping.")
            try:
                lease = self.checkpoint.acquire()
            except (OSError, sqlite3.Error):
                raise SessionConflict("The PAPER workspace is in use or its recovery store is unavailable.") from None
            try:
                self._start(lease)
            except BaseException:
                lease.close()
                raise
            return self.status()

    def _start(self, lease):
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
        self._recovery = self._load_checkpoint(config, now)
        if self._recovery is None:
            self.pause_file.unlink(missing_ok=True)
        else:
            atomic_write(self.pause_file, "")
        self.stop_event = Event()
        self.state, self.error = "running", None
        self._config = config
        self._entry_shadow = EntryValidationShadow() if self._shadow_enabled else None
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
        self._quote_watermarks = {}
        self._recovery_watermarks = {}
        self._session = None
        self._run_started_at = now
        self._signal_mode = strategy["signal_mode"]
        self._quote_source = "unset"
        self._instruments = {}
        self._live_provider = None
        self._observed_signals = {}
        self._evaluated_strategies = set()
        self._live_bars_seen = {}
        self._last_quote_ok_at = None
        self._last_checkpoint_at = None
        self._last_research_write_at = None
        self._last_report_at = None
        self._last_evaluation_at = None
        self._research_write_failures = 0
        self._research_write_failed = False
        if self.research_journal is not None:
            try:
                # The status endpoint can read the journal as soon as start returns.
                self.research_journal.ensure_schema()
            except (OSError, sqlite3.Error) as exc:
                self._research_write_failures += 1
                self._research_write_failed = True
                log.warning("PAPER research journal initialization failed (%s)", type(exc).__name__)
        self._reset_feed_health()
        self._live_symbol_evidence = {}
        self._strategy_observations = {}
        self._live_bars_observed = 0
        evaluation_mode = strategy["evaluation_mode"]
        self._evaluation_mode = evaluation_mode
        self._portfolio_settings = dict(strategy.get("portfolios") or {})
        self._portfolio_curve = {}
        session_seed = {
            "config_hash": config_hash(config),
            "started_at": now.astimezone(UTC).isoformat(),
            "output": str(self.output),
            "evaluation_mode": evaluation_mode,
        }
        self._session_id = "sess-" + hashlib.sha256(
            canonical(session_seed).encode()
        ).hexdigest()[:24]
        if self._recovery is not None:
            self._session_id = self._recovery["session_id"]
            self._run_started_at = datetime.fromisoformat(self._recovery["started_at"])
        if evaluation_mode == "independent":
            resolved_settings = resolve_portfolios(
                strategy["strategies"], strategy.get("portfolios")
            )
            allocated = sum(
                settings.starting_capital_paise()
                for settings in resolved_settings.values()
            )
            portfolio_config = {
                name: settings.to_dict()
                for name, settings in resolved_settings.items()
            }
        else:
            allocated = _money_paise(config["starting_cash_inr"])
            portfolio_config = {}
        live_mode = strategy["signal_mode"] == "live"
        self._snapshot = {
            "capital": {
                "allocated": allocated, "reserved": 0,
                "deployed": 0, "remaining": allocated,
            },
            "strategy": {
                "signal_as_of": None,
                "session_date": now.date().isoformat(),
                "signal_mode": strategy["signal_mode"],
                "evaluation_mode": evaluation_mode,
                "data_source": "live_read_only" if live_mode else "historical_cache",
                "quote_source": "unset",
                "strategies": strategy["strategies"],
                "scan": None,
                "performance": None,
                "portfolios": None,
                "portfolio_settings": portfolio_config,
                "verification": None,
                "rejections_count": 0,
                "outcome": {
                    "status": "running",
                    "detail": "Strategy session starting.",
                },
            },
        }
        if self._recovery is not None:
            saved_books = self._recovery["books"].values()
            reserved = sum(sum(book["daily_reserved_paise"].values()) for book in saved_books)
            self._snapshot["capital"].update(
                deployed=reserved,
                remaining=sum(book["cash_paise"] for book in saved_books),
            )
            self._snapshot["strategy"]["session_id"] = self._session_id
        self.worker = Thread(target=self._run_owned, args=(lease,), name="strategy-paper-session", daemon=True)
        try:
            self.worker.start()
        except RuntimeError:
            self.state, self.error = "failed", "Could not start the strategy paper session."
            raise

    def _record_observation(self, event_type, now, symbol="", **fields):
        recorder = self._recorder
        if recorder is not None:
            try:
                recorder.record(event_type=event_type, observed_at=now, symbol=symbol, **fields)
            except Exception:
                recorder.note_invalid()

    def _record_evaluation(self, now, symbol, token, strategy, side, quote):
        self._record_observation(
            "evaluation", now, symbol, token=token, strategy=strategy, side=side,
            signal_evaluated_at=now, exchange_timestamp=quote.get("timestamp"),
        )

    def _record_candles(self, candles, source):
        now = self._now()
        for candle in candles:
            self._record_observation(
                "candle", now, candle.symbol, token=candle.token, source=source,
                exchange_timestamp=candle.trade_timestamp, interval="1min",
                candle_open_paise=candle.open, candle_high_paise=candle.high,
                candle_low_paise=candle.low, candle_close_paise=candle.close, volume=candle.volume,
            )

    def _run_owned(self, lease):
        try:
            self._run()
        finally:
            lease.close()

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
            "observed_at": self._scan.get("observed_at"),
            "signal_mode": self._scan.get("signal_mode", self._signal_mode),
            "data_source": self._scan.get("data_source"),
            "selection_source": self._scan.get("selection_source"),
            "universe_size": self._scan.get("universe_size"),
            "master_size": self._scan.get("master_size"),
            "screened_count": self._scan.get("screened_count"),
            "shortlist_size": self._scan.get("shortlist_size"),
            "sampled_count": self._scan.get("sampled_count"),
            "sampled_symbols": list(self._scan.get("sampled_symbols") or []),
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
            "signal_mode": self._scan.get("signal_mode", self._signal_mode),
            "data_source": self._scan.get("data_source"),
            "selection_source": self._scan.get("selection_source"),
            "universe_size": self._scan.get("universe_size"),
            "master_size": self._scan.get("master_size"),
            "screened_count": self._scan.get("screened_count"),
            "shortlist_size": self._scan.get("shortlist_size"),
            "sampled_count": self._scan.get("sampled_count"),
            "sampled_symbols": list(self._scan.get("sampled_symbols") or []),
            "candidate_limit": self._scan.get("candidate_limit"),
            "evaluated_count": self._scan.get("evaluated_count"),
            "rejected_count": self._scan.get("rejected_count"),
            "candidates": list(self._scan.get("candidates") or []),
            "rejected_by_reason": dict(sorted(by_reason.items())),
            "rejected_sample": sample,
            "rejected_truncated": max(0, len(rejected) - len(sample)),
            "config": self._scan.get("config"),
        }

    def _verification(self, session: PaperStrategySession) -> Optional[dict]:
        """Live PAPER verification evidence, separate from historical replay.

        A feature is marked ``verified`` only when the controller actually
        observed it on this session's read-only live data. HOLD-only or
        absent signals leave entry/exit explicitly ``unverified``.
        """
        if self._signal_mode != "live":
            return None
        fills = session.all_fills()
        strategies: dict[str, dict] = {}
        signal_verified: list[str] = []
        actionable_verified: list[str] = []
        entry_verified: list[str] = []
        exit_verified: list[str] = []
        for name in session.signal_feed.strategies:
            rec = self._strategy_observations.get(name) or {}
            evaluations = int(rec.get("successful_evaluations", 0))
            sides = dict(rec.get("side_counts") or {})
            actionable = int(sides.get("BUY", 0)) + int(sides.get("SELL", 0))
            eval_ok = evaluations > 0 and int(rec.get("last_candle_count", 0)) > 0
            strategy_fills = [fill for fill in fills if fill.get("strategy") == name]
            entries = [fill for fill in strategy_fills if fill.get("side") == "BUY"]
            exits = [fill for fill in strategy_fills if fill.get("side") == "SELL"]
            last_rejection = next(
                (item for item in reversed(self._rejections) if f" {name} " in item),
                None,
            )
            signal_status = "verified" if eval_ok else "unverified"
            if eval_ok:
                signal_verified.append(name)
            actionable_status = "verified" if actionable > 0 else "unverified"
            if actionable > 0:
                actionable_verified.append(name)
            entry_status = "verified" if entries else "unverified"
            if entries:
                entry_verified.append(name)
            exit_status = "verified" if exits else "unverified"
            if exits:
                exit_verified.append(name)
            if not eval_ok:
                detail = "No successful live strategy evaluation on observed minute bars."
            elif actionable == 0:
                detail = (
                    "Signal evaluation observed on live minute bars; only HOLD/neutral "
                    "signals occurred. No BUY/SELL signal occurred, so entry and exit "
                    "remain unverified."
                )
            elif not entries:
                detail = (
                    "BUY/SELL signal observed on live minute bars, but no simulated "
                    "entry fill occurred; entry and exit remain unverified."
                )
                if last_rejection:
                    detail += f" Latest rejection: {last_rejection}"
            elif not exits:
                detail = (
                    "Simulated entry fill observed from a live signal; no simulated "
                    "exit fill observed yet, so exit remains unverified."
                )
            else:
                detail = "Live signal, simulated entry and simulated exit fills observed."
            strategies[name] = {
                "signal": signal_status,
                "actionable_signal": actionable_status,
                "entry": entry_status,
                "exit": exit_status,
                "evaluations": evaluations,
                "side_counts": sides,
                "last_signal": rec.get("last_signal"),
                "last_rejection": last_rejection,
                "entry_fills": len(entries),
                "exit_fills": len(exits),
                "observed_bars": int(rec.get("last_candle_count", 0) or 0),
                "data_source": rec.get("last_data_source"),
                "last_observed_at": rec.get("last_observed_at"),
                "detail": detail,
            }

        symbols: dict[str, dict] = {}
        minute_sources: set[str] = set()
        for symbol, item in sorted(self._live_symbol_evidence.items()):
            provenance = dict(item.get("provenance") or {})
            source = item.get("source") or provenance.get("source")
            if source:
                minute_sources.add(str(source))
            symbols[symbol] = {
                "source": source,
                "observed_at": item.get("observed_at"),
                "bar_count": item.get("candle_count"),
                "first_bar_at": provenance.get("first_bar_at"),
                "last_bar_at": provenance.get("last_bar_at"),
                "first_close_inr": provenance.get("first_close_inr"),
                "last_close_inr": provenance.get("last_close_inr"),
                "high_inr": provenance.get("high_inr"),
                "low_inr": provenance.get("low_inr"),
                "volume": provenance.get("volume"),
                "skipped_rows": provenance.get("skipped_rows"),
                "rejected_provider_bars": provenance.get("rejected_provider_bars"),
                "latest_completed_bar_at": provenance.get("latest_completed_bar_at"),
                "candle_age_seconds": provenance.get("candle_age_seconds"),
                "max_candle_age_seconds": provenance.get("max_candle_age_seconds"),
                "candles_fresh": provenance.get("candles_fresh"),
                "entry_blocked_reason": item.get("entry_blocked_reason"),
                "rejection_reason": item.get("rejection_reason"),
                "error": provenance.get("error"),
                "cache_written": bool(provenance.get("cache_written", False)),
                "holdout_touched": bool(provenance.get("holdout_touched", False)),
            }
        return {
            "scope": "prospective_live_paper",
            "paper_only": True,
            "live_auto_enabled": False,
            "real_orders_submitted": 0,
            "signal_mode": "live",
            "evaluated_at": self._now().astimezone(UTC).isoformat(),
            "historical_cache_written": False,
            "holdout_touched": False,
            "market_data": {
                "minute_sources": sorted(minute_sources),
                "quote_source": self._quote_source,
                "last_quote_accepted_at": self._last_quote_ok_at,
                "symbols": symbols,
            },
            "strategies": strategies,
            "summary": {
                "signal_verified": signal_verified,
                "actionable_signal_verified": actionable_verified,
                "entry_verified": entry_verified,
                "exit_verified": exit_verified,
                "all_strategies_entry_exit_verified": bool(strategies) and (
                    len(entry_verified) == len(strategies)
                    and len(exit_verified) == len(strategies)
                ),
            },
            "disclosures": [
                "Prospective live PAPER validation uses today's read-only market data only.",
                "No historical replay or holdout decision uses today's data.",
                "Simulated fills only; no broker order endpoint is called and LIVE_AUTO is disabled.",
                "Entry and exit remain unverified unless simulated fills were actually observed.",
            ],
        }

    @staticmethod
    def _position_dict(position: OpenPaperPosition) -> dict:
        return {
            "qty": position.quantity,
            "cost": position.cost_basis_paise,
            "entry_price": position.entry_price_paise,
            "strategy": position.strategy,
            "stop": position.stop_paise,
            "target": position.target_paise,
            "entry_at": position.entry_timestamp.astimezone(UTC).isoformat(),
        }

    def _portfolio_snapshot(
        self, name: str, engine, settings: dict, equity_curve: list[dict],
        bids: Mapping[str, int],
    ) -> dict:
        trades = list(engine.closed_trades)
        equity = engine.marked_equity_paise(bids)
        engine.observe_equity(equity)
        day = self._now().date()
        deployed = sum(position.cost_basis_paise for position in engine.open_positions.values())
        daily_realized = engine.daily_realized_pnl.get(day, 0)
        analytics = compute_metrics(
            trades,
            starting_capital_paise=engine.starting_capital_paise,
            equity_curve_paise=[int(point.get("value", 0)) for point in equity_curve],
            open_positions=len(engine.open_positions),
            unrealized_pnl_paise=engine.unrealized_pnl_paise(bids),
            fees_paid_paise=engine.fees_paid_paise,
            realized_pnl_paise=engine.realized_pnl_paise,
            deployed_paise=deployed,
            daily_realized_paise=daily_realized,
            daily_loss_limit_paise=engine.max_daily_loss_paise,
        )
        return {
            "strategy": name,
            "deployed_paise": deployed,
            "daily_realized_paise": daily_realized,
            "daily_loss_limit_paise": engine.max_daily_loss_paise,
            "settings": dict(settings),
            "starting_capital_paise": engine.starting_capital_paise,
            "cash_paise": engine.cash_paise,
            "realized_pnl_paise": engine.realized_pnl_paise,
            "fees_paid_paise": engine.fees_paid_paise,
            "unrealized_pnl_paise": engine.unrealized_pnl_paise(bids),
            "equity_paise": equity,
            "peak_equity_paise": engine.peak_equity_paise,
            "max_drawdown_paise": engine.max_drawdown_paise,
            "status": engine.status(self._now().date()),
            "performance": engine.performance_report(self._now().date()),
            "analytics": analytics,
            "open_positions": {
                symbol: self._position_dict(position)
                for symbol, position in engine.open_positions.items()
            },
            "closed_trades": [_trade_dict(trade) for trade in trades],
            "equity_curve": [dict(point) for point in equity_curve],
        }

    def _save_checkpoint(self, session, config):
        self.checkpoint.write({
            "session_id": self._session_id,
            "started_at": self._run_started_at.isoformat(),
            "config_hash": config_hash(config),
            "signal_date": session.as_of.isoformat(),
            "books": save_books(session),
            "scan": self._scan,
            "scan_generation": session._scan_generation,
            "evaluated": sorted(session._evaluated_signals),
            "quote_watermarks": self._quote_watermarks,
            **({"entry_shadow": self._entry_shadow.entries}
               if self._entry_shadow is not None else {}),
            "evidence": {key: getattr(self, key) for key in _RECOVERY_EVIDENCE},
        })
        self._last_checkpoint_at = self._now().isoformat()

    def _restore_checkpoint(self, session, saved, live_mode):
        if saved["signal_date"] != session.as_of.isoformat():
            raise ValueError("PAPER checkpoint signal date does not match the session.")
        restore_books(session, saved["books"])
        if self._shadow_enabled or "entry_shadow" in saved:
            self._entry_shadow = EntryValidationShadow(saved.get("entry_shadow"))
            self._entry_shadow.restore_exits(session.books_view())
        for key in _RECOVERY_EVIDENCE:
            setattr(self, key, saved["evidence"][key])
        self._scan = saved["scan"]
        self._quote_watermarks = dict(saved["quote_watermarks"])
        self._recovery_watermarks = dict(self._quote_watermarks)
        session._scan_generation = saved["scan_generation"]
        if not live_mode:
            session.last_scan = self._scan
            session._evaluated_signals = {tuple(key) for key in saved["evaluated"]}
        else:
            for book in session.books_view().values():
                for position in book.open_positions.values():
                    # For quote lookup only. The signal feed retains its dated universe.
                    self._instruments.setdefault(position.token, {
                        "symbol": position.symbol, "token": position.token,
                    })

    def _persist_report(self, data: dict):
        if self.research_journal is None:
            return
        try:
            self.research_journal.record_report(
                data,
                session_id=self._session_id,
                recorded_at=self._now().astimezone(UTC).isoformat(),
                source="strategy_paper_controller",
                report_path=str(self.report),
                provenance={
                    "output_directory": str(self.output),
                    "paper_only": True,
                    "evaluation_mode": self._evaluation_mode,
                },
            )
            self._last_research_write_at = self._now().isoformat()
            self._research_write_failed = False
        except Exception:
            self._research_write_failures += 1
            self._research_write_failed = True
            log.exception("Could not persist the strategy research record")

    def _write_report(self, session: PaperStrategySession, config: dict, today,
                      outcome: tuple[str, str], last_at: Optional[str], last_health: str):
        books = session.books_view() if hasattr(session, "books_view") else {
            "shared": session.decision_engine
        }
        is_independent = getattr(session, "evaluation_mode", "shared") == "independent"
        bids = _bids_from_quotes(self._last_quotes)
        portfolios: dict[str, dict] = {}
        for name, engine in books.items():
            if is_independent:
                settings = dict(session.portfolio_settings[name].to_dict())
                settings["evaluation_mode"] = "independent"
            else:
                settings = {
                    "strategy": "shared",
                    "starting_capital_inr": float(
                        Decimal(engine.starting_capital_paise) / Decimal(100)
                    ),
                    "max_position_inr": float(
                        Decimal(engine.max_position_size_paise) / Decimal(100)
                    ),
                    "risk_per_entry_inr": float(
                        Decimal(engine.risk_per_trade_paise) / Decimal(100)
                    ),
                    "daily_loss_inr": float(
                        Decimal(engine.max_daily_loss_paise) / Decimal(100)
                    ),
                    "max_entries_per_day": engine.max_daily_entries,
                    "max_concurrent_positions": engine.max_concurrent_positions,
                    "source": "paper_config",
                    "evaluation_mode": "shared",
                }
            curve = list(self._portfolio_curve.get(name, []))
            portfolios[name] = self._portfolio_snapshot(
                name, engine, settings, curve, bids
            )

        verification = self._verification(session)
        if is_independent:
            positions: dict[str, dict] = {}
            for name, snapshot in portfolios.items():
                for symbol, position in snapshot["open_positions"].items():
                    positions[f"{name}:{symbol}"] = position
            starting_cash = sum(
                snapshot["starting_capital_paise"] for snapshot in portfolios.values()
            )
            state = {
                "config_hash": hashlib.sha256(canonical(config).encode()).hexdigest(),
                "cash": sum(snapshot["cash_paise"] for snapshot in portfolios.values()),
                "realized": sum(
                    snapshot["realized_pnl_paise"] for snapshot in portfolios.values()
                ),
                "fees": sum(
                    snapshot["fees_paid_paise"] for snapshot in portfolios.values()
                ),
                "positions": positions,
                "quotes": dict(self._last_quotes),
                "daily": {
                    "date": today.isoformat(),
                    "halted": any(
                        bool(engine.daily_halted.get(today, False))
                        for engine in books.values()
                    ),
                    "entries": sum(
                        engine.daily_entries.get(today, 0)
                        for engine in books.values()
                    ),
                    "realized": sum(
                        engine.daily_realized_pnl.get(today, 0)
                        for engine in books.values()
                    ),
                    "reserved": sum(
                        engine.daily_reserved_paise.get(today, 0)
                        for engine in books.values()
                    ),
                },
                "last_at": last_at,
                "last_health": last_health,
                "session_outcome": {"status": outcome[0], "detail": outcome[1]},
            }
            comparison = compare_portfolios({
                name: {"metrics": snapshot["analytics"]}
                for name, snapshot in portfolios.items()
            })
            strategy_extension = {
                "as_of": session.as_of.isoformat(),
                "signal_date": session.as_of.isoformat(),
                "session_date": session.session_date.isoformat(),
                "evaluation_mode": "independent",
                "signal_mode": self._signal_mode,
                "data_source": "live_read_only" if self._signal_mode == "live" else "historical_cache",
                "quote_source": self._quote_source,
                "strategies": list(session.signal_feed.strategies),
                "scan": self._report_scan(),
                "scan_error": self._scan_error,
                "engine": {
                    "evaluation_mode": "independent",
                    "portfolios": len(books),
                    "open_positions": sum(
                        len(engine.open_positions) for engine in books.values()
                    ),
                    "closed_trades": sum(
                        len(engine.closed_trades) for engine in books.values()
                    ),
                },
                "performance": None,
                "portfolios": portfolios,
                "comparison": comparison,
                "accounting_note": (
                    "Independent PAPER portfolios with isolated cash, positions and "
                    "limits. Top-level equity, cash and starting_cash are display-only "
                    "aggregates and are not a combined virtual trading account."
                ),
                "rejections": list(self._rejections[-MAX_REJECTIONS:]),
                "session_id": self._session_id,
            }
            if verification is not None:
                strategy_extension["verification"] = verification
            data = {
                "mode": "PAPER ONLY",
                "data_label": config["data_label"],
                "state": state,
                "starting_cash": starting_cash,
                "equity": session.equity_paise(),
                "config": config,
                "fills": session.all_fills(),
                "events": list(self._events),
                "curve": list(self._curve),
                "strategy": strategy_extension,
            }
        else:
            engine = books["shared"]
            snapshot = portfolios["shared"]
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
                "evaluation_mode": "shared",
                "signal_mode": self._signal_mode,
                "data_source": "live_read_only" if self._signal_mode == "live" else "historical_cache",
                "quote_source": self._quote_source,
                "strategies": list(session.signal_feed.strategies),
                "scan": self._report_scan(),
                "scan_error": self._scan_error,
                "engine": snapshot["status"],
                "performance": snapshot["performance"],
                "portfolios": portfolios,
                "analytics": snapshot["analytics"],
                "rejections": list(self._rejections[-MAX_REJECTIONS:]),
                "session_id": self._session_id,
            }
            if verification is not None:
                strategy_extension["verification"] = verification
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
        self._sample_process_health(final=outcome[0] != "running")
        data["strategy"]["operational_health"] = self._operational_metrics(
            self._now(), outcome[0], sum(len(engine.open_positions) for engine in books.values()),
        )
        if self._entry_shadow is not None:
            data["strategy"]["entry_validation_shadow"] = self._entry_shadow.snapshot(books)
        self.output.mkdir(parents=True, exist_ok=True)
        started = perf_counter()
        self._save_checkpoint(session, config)
        checkpoint_done = perf_counter()
        publish_paper_report(data, self.report, self.html_report, html_writer=self._html_writer)
        published = perf_counter()
        self._last_report_at = self._now().isoformat()
        self._persist_report(data)
        self._write_timings = {
            "checkpoint_ms": (checkpoint_done - started) * 1000,
            "report_publication_ms": (published - checkpoint_done) * 1000,
            "journal_ms": (perf_counter() - published) * 1000,
        }
        with self.lock:
            strategy_snapshot = {
                "signal_as_of": session.as_of.isoformat(),
                "session_date": session.session_date.isoformat(),
                "evaluation_mode": self._evaluation_mode,
                "signal_mode": self._signal_mode,
                "data_source": "live_read_only" if self._signal_mode == "live" else "historical_cache",
                "quote_source": self._quote_source,
                "strategies": list(session.signal_feed.strategies),
                "scan": self._scan_summary(),
                "scan_error": self._scan_error,
                "performance": (
                    None if is_independent else portfolios["shared"]["performance"]
                ),
                "portfolios": {
                    name: {
                        "strategy": name,
                        "settings": snapshot["settings"],
                        "engine": snapshot["status"],
                        "performance": snapshot["performance"],
                        "analytics": snapshot["analytics"],
                        "equity_paise": snapshot["equity_paise"],
                        "equity_curve": snapshot["equity_curve"],
                        "open_positions": len(snapshot["open_positions"]),
                    }
                    for name, snapshot in portfolios.items()
                },
                "portfolio_settings": (
                    {name: snapshot["settings"] for name, snapshot in portfolios.items()}
                    if is_independent else {}
                ),
                "open_positions": sum(
                    len(engine.open_positions) for engine in books.values()
                ),
                "rejections_count": len(self._rejections),
                "outcome": {"status": outcome[0], "detail": outcome[1]},
                "verification": verification,
                "session_id": self._session_id,
            }
            self._snapshot = {
                "capital": {
                    "allocated": sum(
                        snapshot["starting_capital_paise"]
                        for snapshot in portfolios.values()
                    ),
                    "reserved": 0,
                    "deployed": sum(
                        sum(
                            position.cost_basis_paise
                            for position in engine.open_positions.values()
                        )
                        for engine in books.values()
                    ),
                    "remaining": sum(
                        snapshot["cash_paise"] for snapshot in portfolios.values()
                    ),
                },
                "strategy": strategy_snapshot,
            }
        return (
            portfolios["shared"]["performance"]
            if not is_independent else None
        )

    def _append_curve(self, session: PaperStrategySession, at: datetime):
        at_iso = at.astimezone(UTC).isoformat()
        try:
            session.observe_equities()
        except Exception:
            pass
        self._curve.append({
            "at": at_iso,
            "value": int(session.equity_paise()),
        })
        try:
            equities = session.portfolio_equities()
        except Exception:
            equities = {}
        for name, value in equities.items():
            self._portfolio_curve.setdefault(name, []).append({
                "at": at_iso,
                "value": int(value),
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
        evaluation_time = self._now()
        self._last_evaluation_at = evaluation_time.isoformat()
        self._scan_count += 1
        observed_at = now.astimezone(UTC).isoformat()
        self._scan = dict(scan, observed_at=observed_at)
        if self._shadow_enabled:
            self._scan["shadow_observed_at"] = evaluation_time.astimezone(UTC).isoformat()
        live_scan = scan.get("signal_mode") == "live"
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
            if live_scan:
                candle_count = int(candidate.get("candle_count") or 0)
                self._live_bars_observed = max(self._live_bars_observed, candle_count)
                self._live_symbol_evidence[symbol] = {
                    "symbol": symbol,
                    "source": candidate.get("data_source"),
                    "provenance": dict(candidate.get("provenance") or {}),
                    "candle_count": candle_count,
                    "rejection_reason": rejection,
                    "entry_blocked_reason": candidate.get("entry_blocked_reason"),
                    "observed_at": observed_at,
                }
                if candidate.get("entry_blocked_reason"):
                    detail = f"New entries blocked: {candidate['entry_blocked_reason']}"
                    self._event(now, "BLOCK", symbol, detail)
                    self._add_rejection(f"{symbol}: {detail}")
            if rejection:
                self._record_observation("rejection", evaluation_time, symbol, entry_reason="scan_rejected")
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
                self._record_observation(
                    "signal", evaluation_time, symbol, strategy=name, side=side,
                    signal_generated_at=evaluation_time,
                )
                if live_scan:
                    rec = self._strategy_observations.setdefault(name, {
                        "successful_evaluations": 0,
                        "side_counts": {},
                        "last_signal": None,
                        "last_candle_count": 0,
                        "last_data_source": None,
                        "last_observed_at": None,
                    })
                    rec["successful_evaluations"] += 1
                    side_key = str(side).upper()
                    rec["side_counts"][side_key] = rec["side_counts"].get(side_key, 0) + 1
                    rec["last_signal"] = {
                        "strategy": name,
                        "side": side_key,
                        "reason": reason,
                        "confidence": sig.get("confidence"),
                        "entry_inr": sig.get("entry_inr"),
                        "stop_inr": sig.get("stop_inr"),
                        "target_inr": sig.get("target_inr"),
                        "as_of": sig.get("as_of"),
                    }
                    rec["last_candle_count"] = int(candidate.get("candle_count") or 0)
                    rec["last_data_source"] = candidate.get("data_source")
                    rec["last_observed_at"] = observed_at
            if not signal_parts and candidate.get("failures"):
                signal_parts = [f"failures: {'; '.join(candidate['failures'])}"]
            if live_scan:
                detail = (
                    f"Live watchlist ({candidate.get('selection_reason', '')}). "
                    f"Observed {candidate.get('candle_count', 0)} live 1-min bar(s). "
                    f"Signals: {' | '.join(signal_parts) if signal_parts else 'none'}."
                )
            else:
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
    def _load_instruments(self, signal_date, *, live: bool = False):
        if self.instruments is not None:
            return dict(self.instruments), None
        try:
            instruments = HistoricalCache.load_nse_instruments(as_of=signal_date)
        except FileNotFoundError:
            if live:
                return {}, (
                    f"No dated NSE instrument master snapshot on or before "
                    f"{signal_date.isoformat()}; cannot resolve live watchlist symbols."
                )
            return {}, (
                f"No dated NSE instrument master snapshot on or before {signal_date.isoformat()}; "
                "refusing to apply a later or current universe to historical signal decisions."
            )
        except (OSError, ValueError) as exc:
            return {}, f"NSE instrument master unavailable: {type(exc).__name__}: {exc}"
        return dict(instruments), None

    def _fetch_quotes(self, symbols: Sequence[str], config: dict, now: datetime):
        label = config.get("data_label")
        live_mode = self._signal_mode == "live"
        if label == "synthetic":
            self._quote_source = "synthetic_paper_rules"
            if self.offline_quotes is not None:
                self._quote_source = "recorded_paper_quotes"
                try:
                    return self.offline_quotes.quotes(symbols, self._instruments), None
                except (TypeError, KeyError, ValueError) as exc:
                    return [], f"Invalid offline quote batch ({type(exc).__name__})."
            prices = {}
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
                prices[symbol] = ask
            return SyntheticPaperQuotes(prices, lambda: now).quotes(symbols, self._instruments), None
        if live_mode:
            streamed = []
            if self.market_stream is not None:
                streamed = self.market_stream.quotes(symbols, self._instruments)
                available = {row["symbol"] for row in streamed}
                symbols = [symbol for symbol in symbols if symbol not in available]
                self._stream_fallback = bool(symbols)
                if not symbols:
                    self._quote_source = "kotak_sfeed_depth"
                    return streamed, None
            provider = self._live_provider or self.live_market_data
            if provider is None:
                self._quote_source = "unset"
                return [], "Live read-only quote provider is not configured."
            self._quote_source = LIVE_QUOTE_SOURCE
            try:
                raw = provider.quotes(tuple(symbols), self._instruments)
            except Exception as exc:
                if streamed:
                    self._quote_source = "kotak_sfeed_depth"
                    return self.market_stream.cache.snapshot([row["symbol"] for row in streamed]), None
                return [], f"{type(exc).__name__}: {exc}"[:300]
            if not isinstance(raw, list):
                return [], "Live read-only quote provider returned malformed quotes."
            if streamed:
                self._quote_source = "kotak_sfeed_depth_and_rest"
                streamed = self.market_stream.cache.snapshot([row["symbol"] for row in streamed])
            return [*streamed, *raw], None
        if self.broker_quotes is None:
            self._quote_source = "unset"
            return [], "Kotak quote provider is not configured."
        self._quote_source = "kotak_signed_in_paper_quotes"
        try:
            raw = self.broker_quotes(tuple(symbols))
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"[:300]
        return raw, None

    # --------------------------------------------------------------- worker loop
    def _run(self):
        self._recorder = None
        config = self._config
        now_first = self._now()
        today = now_first.date()
        session_times = config["sessions"][today.isoformat()]
        open_time = parse_time(session_times["open"])
        close_time = min(parse_time(session_times["close"]), SESSION_CLOSE)
        entries_until = parse_time(session_times["entries_until"])
        exit_after = parse_time(session_times["exit_after"])
        exit_deadline = datetime.combine(today, min(exit_after, MIS_BROKER_CUTOFF), IST)
        strategy_cfg = validate_strategy_config(config.get("strategy"))
        live_mode = strategy_cfg["signal_mode"] == "live"
        signal_date = today if live_mode else resolve_signal_date(today)
        cache = None
        session: Optional[PaperStrategySession] = None
        final_state, final_error = "stopped", None
        outcome_status, outcome_detail = "incomplete", "The session was stopped before the configured close."
        reached_close = False
        quote_needed_ever = False
        last_quote_ok_at = None
        last_live_scan_at = None
        scan_worker = None
        pending_scan = None
        scan_stop = Event()
        stream_started = False
        last_stream_report = None
        scan_deadline = exit_deadline - timedelta(minutes=3)
        last_scan_health = None
        last_health = self._last_health
        try:
            if config.get("recording", {}).get("enabled"):
                try:
                    recorder = MarketDataRecorder(
                        RecordingConfig(**config["recording"],
                                        db_path=self.report.parent / "market-recording.sqlite3"),
                        session_date=today.isoformat(),
                    )
                    recorder.start()
                    if recorder.enabled:
                        self._recorder = recorder
                        self._record_observation(
                            "lifecycle", now_first,
                            entry_reason="resumed" if self._recovery is not None else "started",
                        )
                except Exception:
                    log.warning("PAPER market recording could not start.")
            if not live_mode:
                cache = self.cache_factory()
            provider = None
            if live_mode:
                provider = self.live_market_data or KotakReadOnlyMarketData()
                self._live_provider = provider
            background_scans = live_mode and (
                self.background_live_scans if self.background_live_scans is not None
                else isinstance(provider, KotakReadOnlyMarketData)
            )
            execution_exit = exit_deadline
            live_candles = provider.minute_candles if provider is not None else None
            if background_scans:
                self._html_writer = LatestHtmlWriter()
                execution_exit = max(
                    datetime.combine(today, entries_until, IST),
                    exit_deadline - timedelta(seconds=self.exit_buffer_seconds),
                )

                def live_candles(symbol, token, trade_date):
                    if scan_stop.is_set() or self.stop_event.is_set() or self._now() >= scan_deadline:
                        raise LiveMarketDataError("Candle scan paused for shutdown or cutoff.")
                    return provider.minute_candles(symbol, token, trade_date)

                scan_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paper-candles")
            instruments, scan_error = self._load_instruments(signal_date, live=live_mode)
            self._instruments = dict(instruments)
            # A later instrument universe must never be applied to a historical
            # signal date. If no point-in-time master exists, run with an empty
            # universe and record the explicit rejection instead of trading.
            self._scan_error = scan_error
            if strategy_cfg["evaluation_mode"] == "independent":
                portfolio_settings = resolve_portfolios(
                    strategy_cfg["strategies"], strategy_cfg.get("portfolios")
                )
                session = IndependentPaperSession(
                    cache,
                    instruments,
                    as_of=signal_date,
                    session_date=today,
                    strategies=strategy_cfg["strategies"],
                    max_candidates=MAX_SESSION_CANDIDATES,
                    signal_mode=strategy_cfg["signal_mode"],
                    live_candles=live_candles,
                    live_symbols=strategy_cfg.get("live_symbols") or [],
                    max_candle_age_seconds=int(strategy_cfg.get(
                        "max_candle_age_seconds", DEFAULT_MAX_CANDLE_AGE_SECONDS
                    )),
                    portfolio_settings=portfolio_settings,
                    slippage_bps=int(config["slippage_bps"]),
                    max_quote_age_seconds=int(config["max_quote_age_seconds"]),
                    entry_start=max(open_time, ENTRY_WINDOW_START),
                    entry_end=min(entries_until, ENTRY_WINDOW_END),
                    exit_after=exit_deadline.time(),
                    advance_exit_start=execution_exit.time() if execution_exit < exit_deadline else None,
                    close_time=close_time,
                )
            else:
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
                    exit_after=exit_deadline.time(),
                    advance_exit_start=execution_exit.time() if execution_exit < exit_deadline else None,
                    close_time=close_time,
                    signal_mode=strategy_cfg["signal_mode"],
                    live_candles=live_candles,
                    live_symbols=strategy_cfg.get("live_symbols") or [],
                    max_candle_age_seconds=int(strategy_cfg.get(
                        "max_candle_age_seconds", DEFAULT_MAX_CANDLE_AGE_SECONDS
                    )),
                )
            if self._recorder is not None:
                session.signal_feed.observe_candles = self._record_candles
                session.observe_evaluation = self._record_evaluation
            if self._recovery is not None:
                self._restore_checkpoint(session, self._recovery, live_mode)
                last_live_scan_at = now_first
                if self._last_quote_ok_at:
                    last_quote_ok_at = datetime.fromisoformat(self._last_quote_ok_at)
                    quote_needed_ever = True
                last_health = "PAPER checkpoint restored. New entries are paused."
                self._last_health = last_health
                self._event(now_first, "STRATEGY", "", last_health)
            self._session = session
            if self._recovery is not None:
                self._write_report(session, config, today, ("running", last_health), self._last_at, last_health)
            elif live_mode:
                watchlist = strategy_cfg.get("live_symbols") or []
                selection = (
                    f"live watchlist {', '.join(watchlist)}" if watchlist
                    else "live current-master ranking"
                )
                self._event(
                    now_first, "STRATEGY", "",
                    f"Prospective live PAPER validation started for {today.isoformat()}. "
                    f"Signals evaluate today's read-only live 1-minute bars via {selection} "
                    f"using {', '.join(strategy_cfg['strategies'])}. "
                    "No historical replay/holdout data is used or written; "
                    "PAPER only; LIVE_AUTO disabled.",
                )
            else:
                allocation_note = (
                    " Independent evaluation mode: each strategy uses its own isolated "
                    "PAPER portfolio."
                    if strategy_cfg["evaluation_mode"] == "independent" else ""
                )
                self._event(
                    now_first, "STRATEGY", "",
                    f"Strategy session started. Signals evaluate complete cached minute session "
                    f"{signal_date.isoformat()} using {', '.join(strategy_cfg['strategies'])}. "
                    f"Execution date {today.isoformat()}.{allocation_note}",
                )
            continuing_scan = self._recovery is not None and (live_mode or self._scan is not None)
            if not continuing_scan and scan_error:
                self._event(now_first, "BLOCK", "", scan_error, once=("scan_error", scan_error))
                self._add_rejection(scan_error)
                last_health = scan_error
                self._last_health = last_health
                self._append_curve(session, now_first)
                self._write_report(
                    session, config, today, ("running", "Strategy scan unavailable."),
                    self._last_at, last_health,
                )
            elif not continuing_scan and not background_scans:
                scan = session.run_scan(max_candidates=MAX_SESSION_CANDIDATES)
                self._record_scan(scan, now_first)
                if live_mode:
                    last_live_scan_at = now_first
                    last_scan_health = (
                        f"Live scan for {today.isoformat()}: {scan.get('sampled_count', 0)} sampled, "
                        f"{scan['evaluated_count']} evaluated, {scan['rejected_count']} rejected, "
                        f"{sum(int(c.get('candle_count') or 0) for c in scan.get('candidates', []))} "
                        "live 1-min bars observed."
                    )
                    last_health = last_scan_health
                else:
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

            self._recovery = None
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

                if self.market_stream is not None and live_mode and not stream_started:
                    self.market_stream.start()
                    stream_started = True
                open_symbols = list(session.open_symbols())
                scan_due = live_mode and not scan_error and now < scan_deadline and (
                    last_live_scan_at is None or
                    now - last_live_scan_at >= timedelta(seconds=self.live_scan_seconds)
                )
                if scan_worker and pending_scan is None and scan_due:
                    pending_scan = scan_worker.submit(session.signal_feed.scan, MAX_SESSION_CANDIDATES)
                if (pending_scan is not None and pending_scan.done()) or (not scan_worker and scan_due):
                    try:
                        if pending_scan is None:
                            scan = session.run_scan(max_candidates=MAX_SESSION_CANDIDATES)
                        else:
                            completed_scan, pending_scan = pending_scan, None
                            if now >= scan_deadline:
                                continue
                            scan = completed_scan.result()
                            session.accept_scan(scan)
                    except Exception as exc:
                        detail = f"Live scan failed: {type(exc).__name__}: {exc}"[:300]
                        self._scan_error = detail
                        last_live_scan_at = now
                        self._event(now, "BLOCK", "", detail, once=("live_scan_error", detail))
                        self._add_rejection(detail)
                        last_health = detail
                        self._last_health = last_health
                        # Discard stale strategy decisions. Valid quotes can still close open risk.
                        session.last_scan = None
                    else:
                        self._scan_error = None
                        last_live_scan_at = self._now()
                        self._record_scan(scan, now)
                        last_scan_health = (
                            f"Live scan for {today.isoformat()}: {scan.get('sampled_count', 0)} sampled, "
                            f"{scan['evaluated_count']} evaluated, {scan['rejected_count']} rejected, "
                            f"{sum(int(c.get('candle_count') or 0) for c in scan.get('candidates', []))} "
                            "live 1-min bars observed."
                        )
                        last_health = last_scan_health
                        self._last_health = last_health
                        open_symbols = list(session.open_symbols())
                now = self._now()
                if now.date() != today or now.time() >= close_time:
                    reached_close = True
                    break
                needed: list[str] = []
                actionable = self._actionable_symbols(session) if session.last_scan and not self._scan_error else []
                if live_mode and now >= exit_deadline:
                    actionable = strategy_cfg.get("live_symbols") or actionable
                for symbol in [*open_symbols, *actionable]:
                    if symbol not in needed:
                        needed.append(symbol)
                paused = self.pause_file.exists()
                self._quotes_expected = bool(needed)
                if needed:
                    quote_needed_ever = True
                    raw_quotes, feed_error = self._fetch_quotes(needed, config, now)
                    now = self._now()
                    if now.date() != today or now.time() >= close_time:
                        reached_close = True
                        break
                    if feed_error:
                        self._positions_awaiting_quotes = open_symbols
                        if live_mode:
                            self._last_quotes = {}
                            session.last_quotes = {}
                        self._note_quote_batch(now, {}, requested=len(needed), failed=True)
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
                        processing_started = perf_counter()
                        valid, reasons, snapshot_errors = validate_quote_snapshot(
                            raw_quotes, needed, now,
                            max_quote_age_seconds=int(config["max_quote_age_seconds"]),
                            max_spread_bps=int(config["max_spread_bps"]),
                        )
                        for error in snapshot_errors:
                            detail = f"Quote snapshot error: {error}"
                            self._event(now, "FEED", "", detail, once=("snapshot", error))
                            self._add_rejection(detail)
                        fresh_symbols = set(valid)
                        for symbol, quote in list(valid.items()):
                            previous = (
                                self._quote_watermarks if self.market_stream is not None else self._recovery_watermarks
                            ).get(symbol)
                            if previous and quote["quote_time"] <= datetime.fromisoformat(previous):
                                del valid[symbol]
                                reasons[symbol] = "Quote was already processed by PAPER."
                        for symbol, reason in reasons.items():
                            detail = f"Quote rejected: {reason}"
                            self._event(now, "BLOCK", symbol, detail,
                                        once=("quote", symbol, reason))
                            self._add_rejection(f"{symbol}: {detail}")
                        self._note_quote_batch(now, valid, requested=len(needed))
                        if valid:
                            last_quote_ok_at = now
                            self._last_at = now.astimezone(UTC).isoformat()
                            self._last_quote_ok_at = self._last_at
                            self._last_quotes = {
                                symbol: {
                                    key: value
                                    for key, value in quote.items()
                                    if key != "quote_time"
                                }
                                for symbol, quote in valid.items()
                            }
                        else:
                            # A fully rejected batch supersedes earlier accepted
                            # quotes; reports must not keep marking positions
                            # with stale bids the session no longer holds.
                            self._last_quotes = {}
                        if self._recorder is not None:
                            for symbol, quote in valid.items():
                                self._record_observation(
                                    "quote", now, symbol, source=self._quote_source,
                                    exchange_timestamp=quote["timestamp"],
                                    **{key: quote.get(key) for key in (
                                        "bid_paise", "ask_paise", "bid_size", "ask_size"
                                    )},
                                )
                        result = session.process_quotes(valid, now, paused=paused)
                        if self._shadow_enabled and result["fills"]:
                            try:
                                self._entry_shadow.consume(
                                    result["fills"], session.books_view(), valid,
                                    self._scan or {}, quote_source=self._quote_source,
                                    max_quote_age_seconds=config["max_quote_age_seconds"],
                                )
                            except Exception:
                                log.exception("Could not capture PAPER entry shadow evidence")
                                self._entry_shadow.restore_exits(session.books_view())
                        if self._recorder is not None:
                            for rejection in result["rejections"]:
                                words = rejection.partition(":")[0].split()
                                if len(words) == 3 and words[2] in {"BUY", "SELL"}:
                                    symbol, strategy, side = words
                                    self._record_observation(
                                        "rejection", now, symbol, strategy=strategy, side=side,
                                        entry_reason="execution_block",
                                    )
                            for fill in result["fills"]:
                                fields = dict(
                                    strategy=fill["strategy"], side=fill["side"],
                                    quantity=fill["qty"], price_paise=fill["price"],
                                    exchange_timestamp=valid[fill["symbol"]]["timestamp"],
                                    fill_timestamp=fill["at"],
                                    execution_id=f"{fill['strategy']}:{fill['symbol']}:{fill['side']}:{fill['at']}",
                                    exit_reason=fill.get("exit_reason"),
                                )
                                self._record_observation("decision", now, fill["symbol"], **fields)
                                self._record_observation("fill", now, fill["symbol"], **fields)
                        for fill in result["fills"]:
                            quote = valid[fill["symbol"]]
                            fill["quote_timestamp"] = quote["timestamp"]
                            fill["observed_spread_paise"] = quote["ask_paise"] - quote["bid_paise"]
                            fill["quote_age_at_decision_seconds"] = (now - quote["quote_time"]).total_seconds()
                            fill["scan_generation"] = session._scan_generation
                        for symbol, quote in valid.items():
                            stamp = quote["timestamp"]
                            self._quote_watermarks[symbol] = max(stamp, self._quote_watermarks.get(symbol, stamp))
                        self._consume_result(result, config, now, paused)
                        self._positions_awaiting_quotes = [
                            symbol for symbol in session.open_symbols() if symbol not in fresh_symbols
                        ]
                        self._quote_processing_ms = (perf_counter() - processing_started) * 1000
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
                        report_at = perf_counter()
                        if (
                            not stream_started or result["fills"] or last_stream_report is None
                            or report_at - last_stream_report >= self.poll_seconds
                        ):
                            self._append_curve(session, now)
                            self._write_report(
                                session, config, today, ("running", last_health),
                                self._last_at, last_health,
                            )
                            last_stream_report = report_at
                else:
                    if self._scan_error:
                        last_health = self._scan_error
                    elif not paused and live_mode:
                        last_health = (
                            f"{last_scan_health or 'Live scan has not produced candidates.'} "
                            "No actionable signals or open positions."
                        )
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
                wait_seconds = self.poll_seconds
                if isinstance(provider, KotakReadOnlyMarketData) and pending_scan is not None:
                    wait_seconds = max(wait_seconds, provider.minimum_request_interval + 0.25)
                if background_scans and now < execution_exit:
                    wait_seconds = min(wait_seconds, max(0, (execution_exit - self._now()).total_seconds()))
                wake_due = perf_counter() + wait_seconds
                if stream_started and needed and not self._stream_fallback:
                    self.market_stream.changed.wait(wait_seconds)
                    self.market_stream.changed.clear()
                else:
                    self.stop_event.wait(wait_seconds)
                wake_delay = (perf_counter() - wake_due) * 1000
                if wake_delay >= 0:
                    self._max_poll_wake_delay_ms = max(self._max_poll_wake_delay_ms or 0, wake_delay)

            if reached_close:
                close_dt = datetime.combine(today, close_time, IST)
                allowance = config["max_quote_age_seconds"] + max(1, int(self.poll_seconds))
                if session.open_positions_count() > 0:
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
                elif live_mode and self._live_bars_observed <= 0:
                    final_state = "incomplete"
                    outcome_status = "incomplete"
                    outcome_detail = (
                        "No live minute bars were observed for the configured symbols; "
                        "live strategy validation is unavailable."
                    )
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
            if session is not None and not self.checkpoint.path.exists():
                try:
                    self._write_report(
                        session, config, today, ("incomplete", final_error),
                        self._last_at, final_error,
                    )
                except Exception:
                    log.exception("Could not save the failed strategy paper report")
        finally:
            scan_stop.set()
            if self._html_writer is not None:
                try:
                    self._html_writer.close()
                except RuntimeError:
                    final_state, final_error = "incomplete", "PAPER HTML publication failed."
                    outcome_status, outcome_detail = final_state, final_error
                    log.exception("Could not flush final PAPER HTML")
                finally:
                    self._html_writer = None
            if stream_started:
                self.market_stream.close()
            if scan_worker is not None:
                scan_worker.shutdown(wait=True, cancel_futures=True)
            if cache is not None:
                close = getattr(cache, "close", None)
                if close is not None:
                    try:
                        close()
                    except Exception:
                        pass
            if self._recorder is not None:
                self._record_observation("lifecycle", self._now(), exit_reason=outcome_status)
                try:
                    if not self._recorder.close():
                        log.warning("PAPER recording shut down with uncommitted observations.")
                except Exception:
                    log.warning("PAPER recording shutdown failed.")
            with self.lock:
                self.state, self.error = final_state, final_error
                if self._snapshot and self._recorder is not None:
                    self._snapshot.setdefault("strategy", {})["recording"] = self._recorder.stats
                if self._snapshot:
                    strategy = self._snapshot.setdefault("strategy", {})
                    strategy["outcome"] = {"status": outcome_status, "detail": outcome_detail}
