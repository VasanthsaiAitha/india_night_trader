"""Optional, disabled-by-default PAPER market data recorder.

Records timestamped market observations for future replay without introducing
additional broker requests or blocking the execution loop.

Design notes
------------
* Disabled by default. Recording is only enabled when an explicit
  ``RecordingConfig`` with ``enabled=True`` is supplied, which requires the
  operator to have established storage and retention permissions separately.
* Observations are queued in a bounded ``collections.deque``; when the queue
  is full the oldest observation is dropped and a dropped counter is
  incremented. This never blocks the caller.
* PAPER starts a background writer. The writer keeps an in-flight batch until
  commit and retries with the same identities.
* All prices are stored in integer paise. Timestamps are timezone-aware UTC
  ISO-8601 strings.
* No candle or quote is ever fabricated. Only observed values are recorded.
* Storage is an isolated SQLite database under ``output/market-data/`` so the
  recorder can be disabled or removed without touching the historical cache,
  research journal or live journal.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from collections import deque
from uuid import uuid4
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Mapping, Optional, Sequence

from backend.core.paths import ROOT
from backend.core.market_time import UTC


DEFAULT_DB_PATH = ROOT / "output" / "market-data" / "market_data_recorder.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS recorder_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS market_data_observations (
    observation_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    session_date TEXT,
    strategy TEXT,
    side TEXT,
    quantity INTEGER,
    price_paise INTEGER,
    execution_id TEXT,
    symbol TEXT NOT NULL,
    token TEXT,
    exchange_timestamp TEXT,
    observed_at TEXT NOT NULL,
    source TEXT NOT NULL,
    bid_paise INTEGER,
    ask_paise INTEGER,
    bid_size INTEGER,
    ask_size INTEGER,
    last_traded_price_paise INTEGER,
    volume INTEGER,
    interval TEXT,
    candle_open_paise INTEGER,
    candle_high_paise INTEGER,
    candle_low_paise INTEGER,
    candle_close_paise INTEGER,
    signal_generated_at TEXT,
    signal_evaluated_at TEXT,
    fill_timestamp TEXT,
    entry_reason TEXT,
    exit_reason TEXT,
    UNIQUE(run_id, sequence)
);
CREATE TABLE IF NOT EXISTS recorder_runs (
    run_id TEXT PRIMARY KEY,
    session_date TEXT,
    sealed INTEGER NOT NULL,
    attempted INTEGER NOT NULL,
    dropped INTEGER NOT NULL,
    invalid INTEGER NOT NULL,
    write_errors INTEGER NOT NULL,
    pruned INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_observations_symbol_time
    ON market_data_observations(symbol, exchange_timestamp);
CREATE INDEX IF NOT EXISTS idx_observations_observed_at
    ON market_data_observations(observed_at);
"""


@dataclass
class RecordingConfig:
    """Configuration for the PAPER market data recorder.

    All fields default to safe, disabled values. The operator must explicitly
    set ``enabled=True`` and provide storage/retention parameters before any
    observation is recorded.
    """

    enabled: bool = False
    db_path: Path = DEFAULT_DB_PATH
    max_queue_records: int = 10_000
    max_stored_records: int = 1_000_000
    retention_days: int = 90
    source: str = "paper_market_recorder"
    # Permissions established by the operator (not verified by this module).
    storage_permission_confirmed: bool = False
    retention_permission_confirmed: bool = False

    def __post_init__(self):
        self.db_path = Path(self.db_path)
        if self.db_path.suffix not in {".db", ".sqlite", ".sqlite3"}:
            raise ValueError("Recording requires a dedicated SQLite file.")
        for field, upper in (("max_queue_records", 100_000),
                             ("max_stored_records", 10_000_000), ("retention_days", 3650)):
            value = getattr(self, field)
            if type(value) is not int or not 1 <= value <= upper:
                raise ValueError(f"Invalid recorder {field}.")
        for field in ("enabled", "storage_permission_confirmed", "retention_permission_confirmed"):
            if type(getattr(self, field)) is not bool:
                raise ValueError(f"Invalid recorder {field}.")

    def is_authorized(self) -> bool:
        """Return True only when recording is enabled and permissions are set."""
        return bool(
            self.enabled
            and self.storage_permission_confirmed
            and self.retention_permission_confirmed
        )


class MarketDataRecorder:
    """Bounded, non-blocking recorder for PAPER market observations.

    ``record()`` appends to an in-memory deque without doing SQLite I/O.
    Standalone callers can use ``flush()`` or start the background writer.
    """

    def __init__(self, config: Optional[RecordingConfig] = None, *, session_date=None):
        self.config = config or RecordingConfig()
        self._lock = threading.Lock()
        self._queue: deque[dict] = deque(maxlen=self.config.max_queue_records)
        self._dropped = 0
        self._recorded = 0
        self._flushed = 0
        self._initialized = False
        self._init_lock = threading.Lock()
        self._writer = threading.Lock()
        self._wake = threading.Event()
        self._closing = threading.Event()
        self._worker = None
        self._run_id = uuid4().hex
        self._session_date = session_date
        self._pending = ()
        self._sequence = self._invalid = self._errors = self._pruned = 0
        self._sealed = False
        self._last_metrics = None

    def note_invalid(self):
        with self._lock:
            self._invalid += 1
        self._wake.set()

    def start(self):
        with self._lock:
            if self.enabled and self._worker is None:
                worker = threading.Thread(target=self._drain, name="paper-recorder", daemon=True)
                worker.start()
                self._worker = worker

    def _drain(self):
        failures = 0
        while True:
            self._wake.clear()
            try:
                self.flush()
                failures = 0
                if self._closing.is_set() and not self.queue_size:
                    return
            except (OSError, sqlite3.Error, ValueError):
                failures += 1
                if self._closing.is_set() and failures >= 3:
                    return
                self._closing.wait(min(0.05 * 2 ** min(failures, 5), 1))
                continue
            if not self.queue_size:
                self._wake.wait(0.25)

    # ------------------------------------------------------------------ config
    @property
    def enabled(self) -> bool:
        return self.config.is_authorized()

    @property
    def dropped_count(self) -> int:
        with self._lock:
            return self._dropped

    @property
    def queue_size(self) -> int:
        with self._lock:
            return len(self._queue) + len(self._pending)

    @property
    def stats(self) -> dict:
        with self._lock:
            return {
                "enabled": self.enabled,
                "queued_records": len(self._queue) + len(self._pending),
                "run_id": self._run_id,
                "invalid_records": self._invalid,
                "write_errors": self._errors,
                "pruned_records": self._pruned,
                "sealed": self._sealed,
                "max_queue_records": self.config.max_queue_records,
                "dropped_records": self._dropped,
                "recorded_records": self._recorded,
                "flushed_records": self._flushed,
                "max_stored_records": self.config.max_stored_records,
                "retention_days": self.config.retention_days,
                "db_path": str(self.config.db_path),
                "storage_permission_confirmed": self.config.storage_permission_confirmed,
                "retention_permission_confirmed": self.config.retention_permission_confirmed,
            }

    # ------------------------------------------------------------------ storage
    def _ensure_schema(self) -> None:
        if self._initialized:
            return
        with self._init_lock:
            if self._initialized:
                return
            self.config.db_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(self._connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                )}
                if tables:
                    if "recorder_meta" not in tables:
                        raise ValueError("Recorder requires a dedicated SQLite file.")
                    version = db.execute(
                        "SELECT value FROM recorder_meta WHERE key='schema_version'"
                    ).fetchone()
                    if version is None or version[0] != "2":
                        raise ValueError("Unsupported recorder schema. Select a new recording file.")
                for statement in SCHEMA.split(";"):
                    if statement.strip():
                        db.execute(statement)
                db.execute(
                    "INSERT INTO recorder_meta(key, value) VALUES('schema_version', '2') "
                    "ON CONFLICT(key) DO NOTHING",
                )
                db.execute(
                    "INSERT INTO recorder_meta(key, value) VALUES('created_at', ?) "
                    "ON CONFLICT(key) DO NOTHING",
                    (datetime.now(UTC).isoformat(),),
                )
                db.commit()
            self._initialized = True

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.config.db_path, timeout=0.1)
        db.row_factory = sqlite3.Row
        return db

    # ------------------------------------------------------------------ record
    def record(
        self,
        *,
        symbol: str,
        exchange_timestamp: Optional[str] = None,
        source: Optional[str] = None,
        observed_at: Optional[str] = None,
        token: Optional[str] = None,
        bid_paise: Optional[int] = None,
        ask_paise: Optional[int] = None,
        bid_size: Optional[int] = None,
        ask_size: Optional[int] = None,
        last_traded_price_paise: Optional[int] = None,
        volume: Optional[int] = None,
        interval: Optional[str] = None,
        candle_open_paise: Optional[int] = None,
        candle_high_paise: Optional[int] = None,
        candle_low_paise: Optional[int] = None,
        candle_close_paise: Optional[int] = None,
        signal_generated_at: Optional[str] = None,
        signal_evaluated_at: Optional[str] = None,
        fill_timestamp: Optional[str] = None,
        entry_reason: Optional[str] = None,
        exit_reason: Optional[str] = None,
        payload: Optional[Mapping] = None,
        event_type: str = "observation",
        strategy: Optional[str] = None,
        side: Optional[str] = None,
        quantity: Optional[int] = None,
        price_paise: Optional[int] = None,
        execution_id: Optional[str] = None,
    ) -> bool:
        """Record one market observation.

        Returns True when the observation was accepted into the queue, False
        when recording is disabled, invalid or the in-flight batch occupies
        all capacity. The legacy payload argument is intentionally discarded.
        """
        if not self.enabled or self._closing.is_set():
            return False

        # Normalize and validate timestamps without blocking.
        try:
            times = {
                key: self._utc(value) if value is not None else None
                for key, value in {
                    "exchange_timestamp": exchange_timestamp,
                    "observed_at": observed_at if observed_at is not None else datetime.now(UTC),
                    "signal_generated_at": signal_generated_at,
                    "signal_evaluated_at": signal_evaluated_at,
                    "fill_timestamp": fill_timestamp,
                }.items()
            }
            if event_type not in {"observation", "quote", "candle", "signal", "evaluation",
                                  "decision", "fill", "rejection", "lifecycle"}:
                raise ValueError("Invalid recorder event type.")
            if any(value is not None and (not isinstance(value, str) or len(value) > 256)
                   for value in (symbol, source, interval, strategy, side, execution_id,
                                 entry_reason, exit_reason)):
                raise ValueError("Invalid recorder text field.")
            if any(value is not None and (type(value) is not int or not 0 <= value < 2**63)
                   for value in (quantity, price_paise, bid_paise, ask_paise, bid_size, ask_size,
                                 last_traded_price_paise, volume, candle_open_paise,
                                 candle_high_paise, candle_low_paise, candle_close_paise)):
                raise ValueError("Invalid recorder numeric value.")
        except (TypeError, ValueError, OverflowError):
            with self._lock:
                self._invalid += 1
            self._wake.set()
            return False

        observation = {
            "run_id": self._run_id,
            "event_type": event_type,
            "session_date": self._session_date,
            "strategy": strategy,
            "side": side,
            "quantity": quantity,
            "price_paise": price_paise,
            "execution_id": execution_id,
            "symbol": str(symbol),
            "token": str(token) if token is not None else None,
            **times,
            "source": source or self.config.source,
            "bid_paise": bid_paise,
            "ask_paise": ask_paise,
            "bid_size": bid_size,
            "ask_size": ask_size,
            "last_traded_price_paise": last_traded_price_paise,
            "volume": volume,
            "interval": interval,
            "candle_open_paise": candle_open_paise,
            "candle_high_paise": candle_high_paise,
            "candle_low_paise": candle_low_paise,
            "candle_close_paise": candle_close_paise,
            "entry_reason": entry_reason,
            "exit_reason": exit_reason,
        }

        with self._lock:
            if self._closing.is_set():
                return False
            self._sequence += 1
            observation["sequence"] = self._sequence
            observation["observation_id"] = f"{self._run_id}:{self._sequence}"
            if len(self._queue) + len(self._pending) >= self.config.max_queue_records:
                self._dropped += 1
                if not self._queue:
                    return False
                self._queue.popleft()
            self._queue.append(observation)
        self._wake.set()
        return True

    @staticmethod
    def _utc(value):
        value = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value
        if not isinstance(value, datetime) or value.utcoffset() is None:
            raise ValueError("Recorder timestamps must have a UTC offset.")
        return value.astimezone(UTC).isoformat(timespec="microseconds")

    def record_quote(
        self,
        *,
        symbol: str,
        exchange_timestamp: str,
        observed_at: Optional[str] = None,
        source: Optional[str] = None,
        bid_paise: Optional[int] = None,
        ask_paise: Optional[int] = None,
        bid_size: Optional[int] = None,
        ask_size: Optional[int] = None,
        last_traded_price_paise: Optional[int] = None,
        volume: Optional[int] = None,
        **extra,
    ) -> bool:
        """Convenience: record a two-sided quote observation."""
        return self.record(
            symbol=symbol,
            exchange_timestamp=exchange_timestamp,
            observed_at=observed_at,
            source=source,
            event_type="quote",
            bid_paise=bid_paise,
            ask_paise=ask_paise,
            bid_size=bid_size,
            ask_size=ask_size,
            last_traded_price_paise=last_traded_price_paise,
            volume=volume,
            **extra,
        )

    def record_candle(
        self,
        *,
        symbol: str,
        exchange_timestamp: str,
        observed_at: Optional[str] = None,
        source: Optional[str] = None,
        interval: Optional[str] = None,
        open_paise: Optional[int] = None,
        high_paise: Optional[int] = None,
        low_paise: Optional[int] = None,
        close_paise: Optional[int] = None,
        volume: Optional[int] = None,
        **extra,
    ) -> bool:
        """Convenience: record a candle observation."""
        return self.record(
            symbol=symbol,
            exchange_timestamp=exchange_timestamp,
            observed_at=observed_at,
            source=source,
            event_type="candle",
            interval=interval,
            candle_open_paise=open_paise,
            candle_high_paise=high_paise,
            candle_low_paise=low_paise,
            candle_close_paise=close_paise,
            volume=volume,
            **extra,
        )

    def record_signal(
        self,
        *,
        symbol: str,
        exchange_timestamp: str,
        signal_generated_at: str,
        signal_evaluated_at: Optional[str] = None,
        entry_reason: Optional[str] = None,
        exit_reason: Optional[str] = None,
        **extra,
    ) -> bool:
        """Convenience: record a signal observation."""
        return self.record(
            symbol=symbol,
            exchange_timestamp=exchange_timestamp,
            event_type="signal",
            signal_generated_at=signal_generated_at,
            signal_evaluated_at=signal_evaluated_at,
            entry_reason=entry_reason,
            exit_reason=exit_reason,
            **extra,
        )

    def record_fill(
        self,
        *,
        symbol: str,
        exchange_timestamp: str,
        fill_timestamp: str,
        entry_reason: Optional[str] = None,
        exit_reason: Optional[str] = None,
        **extra,
    ) -> bool:
        """Convenience: record a simulated fill observation."""
        return self.record(
            symbol=symbol,
            exchange_timestamp=exchange_timestamp,
            event_type="fill",
            fill_timestamp=fill_timestamp,
            entry_reason=entry_reason,
            exit_reason=exit_reason,
            **extra,
        )

    # ------------------------------------------------------------------ flush
    def flush(self) -> int:
        """Persist all queued observations to SQLite.

        Returns the number of records written. Enforces ``max_stored_records``
        and ``retention_days`` by deleting the oldest records first when the
        store would exceed its limits.
        """
        if not self.enabled:
            return 0
        with self._writer:
            with self._lock:
                if not self._pending:
                    self._pending = tuple(self._queue.popleft()
                                          for _ in range(min(len(self._queue), 256)))
                batch = self._pending
                sealed = self._closing.is_set() and not self._queue
                counters = (self._sequence, self._dropped, self._invalid, self._errors, self._pruned)
            if not batch and self._last_metrics == (sealed, counters):
                return 0
            try:
                self._ensure_schema()
                with closing(self._connect()) as db, db:
                    if batch:
                        names = ", ".join(batch[0])
                        values = ", ".join(":" + key for key in batch[0])
                        db.executemany(
                            f"INSERT INTO market_data_observations ({names}) VALUES ({values}) "
                            "ON CONFLICT(observation_id) DO NOTHING", batch,
                        )
                    pruned = self._enforce_retention(db)
                    attempted, dropped, invalid, errors, previous_pruned = counters
                    db.execute(
                        "INSERT INTO recorder_runs VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(run_id) DO UPDATE SET sealed=excluded.sealed, "
                        "attempted=excluded.attempted, dropped=excluded.dropped, "
                        "invalid=excluded.invalid, write_errors=excluded.write_errors, "
                        "pruned=max(recorder_runs.pruned, excluded.pruned)",
                        (self._run_id, self._session_date, sealed, attempted, dropped,
                         invalid, errors, previous_pruned + pruned),
                    )
            except (OSError, sqlite3.Error, ValueError):
                with self._lock:
                    self._errors += 1
                raise
            with self._lock:
                self._pending = ()
                self._recorded += len(batch)
                self._flushed += len(batch)
                self._pruned += pruned
                self._sealed = sealed
                self._last_metrics = (sealed, (*counters[:-1], counters[-1] + pruned))
            return len(batch)

    def _enforce_retention(self, db: sqlite3.Connection) -> int:
        cutoff = self._utc(datetime.now(UTC) - timedelta(days=self.config.retention_days))
        aged = db.execute(
            "DELETE FROM market_data_observations WHERE observed_at < ?", (cutoff,)
        ).rowcount
        count = db.execute("SELECT COUNT(*) FROM market_data_observations").fetchone()[0]
        excess = max(0, count - self.config.max_stored_records)
        over_limit = db.execute(
            "DELETE FROM market_data_observations WHERE observation_id IN ("
            "SELECT observation_id FROM market_data_observations ORDER BY observed_at, run_id, sequence LIMIT ?)",
            (excess,),
        ).rowcount
        return aged + over_limit

    def close(self, timeout: float = 2) -> bool:
        if not self.enabled:
            return True
        self._closing.set()
        self.start()
        self._wake.set()
        self._worker.join(timeout)
        return self.stats["sealed"]

    # ------------------------------------------------------------------ query
    def count_by_symbol(self, symbol: str) -> int:
        """Return the number of stored observations for a symbol."""
        if not self.config.db_path.is_file():
            return 0
        try:
            with closing(self._connect()) as db:
                row = db.execute(
                    "SELECT COUNT(*) AS c FROM market_data_observations WHERE symbol=?",
                    (symbol,),
                ).fetchone()
        except sqlite3.OperationalError:
            return 0
        return int(row[0]) if row else 0

    def observations_for_symbol(
        self,
        symbol: str,
        *,
        from_timestamp: Optional[str] = None,
        to_timestamp: Optional[str] = None,
        limit: int = 1000,
    ) -> Sequence[dict]:
        """Return stored observations for a symbol, newest first."""
        if not self.config.db_path.is_file():
            return []
        clauses = ["symbol=?"]
        params: list = [symbol]
        if from_timestamp:
            clauses.append("exchange_timestamp >= ?")
            params.append(self._utc(from_timestamp))
        if to_timestamp:
            clauses.append("exchange_timestamp <= ?")
            params.append(self._utc(to_timestamp))
        where = " AND ".join(clauses)
        try:
            with closing(self._connect()) as db:
                rows = db.execute(
                    f"""SELECT * FROM market_data_observations
                        WHERE {where}
                        ORDER BY exchange_timestamp DESC, observed_at DESC, sequence DESC
                        LIMIT ?""",
                    params + [max(1, min(int(limit), 10_000))],
                ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [dict(r) for r in rows]
