"""Incremental offline daily-data pipeline for the full equity universe.

Builds and maintains a local daily OHLCV store from **authorized local datasets**
and synthetic fixtures. It contacts no broker, downloads nothing and writes only
inside its own isolated SQLite file.

Capabilities
------------
* Historical daily OHLCV ingestion from CSV/Parquet-style row mappings.
* Incremental updates: only sessions after the stored high-water mark are added.
* Corporate actions: splits/bonuses recorded with provenance and applied to
  history via an explicit, auditable adjustment factor.
* Historical instrument identity: token/symbol/ISIN changes are preserved rather
  than overwritten, so a point-in-time query resolves the identity that was true
  then.
* Dataset provenance: every row records its source and ingest run.
* Freshness verification and missing-data detection against the NSE calendar.
* Resumable imports: a run can be interrupted and resumed by session boundary.
* Duplicate prevention: ``(token, trade_date)`` is the primary key.
* Trading-calendar validation: rows outside the verified calendar, weekend rows
  and future-dated rows are rejected with explicit reasons.

The module never fabricates a price. A missing session is *reported as missing*.
"""

from __future__ import annotations

import csv
import hashlib
import logging
import sqlite3
import threading
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Sequence
from uuid import uuid4

from backend.core.market_time import IST, NSE_CALENDAR
from backend.core.money import paise

log = logging.getLogger(__name__)

DEFAULT_DB = Path("output") / "daily-pipeline" / "daily_history.sqlite3"

SCHEMA_VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS pipeline_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dataset_runs (
    run_id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    rows_seen INTEGER NOT NULL DEFAULT 0,
    rows_accepted INTEGER NOT NULL DEFAULT 0,
    rows_rejected INTEGER NOT NULL DEFAULT 0,
    rows_skipped_duplicate INTEGER NOT NULL DEFAULT 0,
    last_session TEXT,
    resume_token TEXT
);
CREATE TABLE IF NOT EXISTS daily_ohlcv (
    token TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    open_paise INTEGER NOT NULL,
    high_paise INTEGER NOT NULL,
    low_paise INTEGER NOT NULL,
    close_paise INTEGER NOT NULL,
    volume INTEGER NOT NULL,
    source TEXT NOT NULL,
    run_id TEXT NOT NULL,
    ingested_at TEXT NOT NULL,
    adjusted INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (token, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_date ON daily_ohlcv (trade_date);
CREATE TABLE IF NOT EXISTS instrument_identity (
    token TEXT NOT NULL,
    symbol TEXT NOT NULL,
    isin TEXT,
    series TEXT,
    valid_from TEXT NOT NULL,
    valid_to TEXT,
    PRIMARY KEY (token, valid_from)
);
CREATE TABLE IF NOT EXISTS corporate_actions (
    action_id TEXT PRIMARY KEY,
    token TEXT NOT NULL,
    kind TEXT NOT NULL,
    ratio_numerator INTEGER NOT NULL,
    ratio_denominator INTEGER NOT NULL,
    effective_date TEXT NOT NULL,
    source TEXT NOT NULL,
    ingested_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actions_token ON corporate_actions (token, effective_date);
CREATE TABLE IF NOT EXISTS data_gaps (
    token TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    detected_at TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (token, trade_date)
);
"""


class PipelineError(RuntimeError):
    """Raised for operator-correctable pipeline failures."""


@dataclass
class IngestResult:
    run_id: str
    source: str
    rows_seen: int = 0
    rows_accepted: int = 0
    rows_rejected: int = 0
    rows_skipped_duplicate: int = 0
    last_session: Optional[str] = None
    rejections: list = None
    resume_token: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "source": self.source,
            "rows_seen": self.rows_seen,
            "rows_accepted": self.rows_accepted,
            "rows_rejected": self.rows_rejected,
            "rows_skipped_duplicate": self.rows_skipped_duplicate,
            "last_session": self.last_session,
            "rejections": list(self.rejections or [])[:200],
            "resume_token": self.resume_token,
        }


def _coerce_date(value) -> date:
    if isinstance(value, datetime):
        return value.astimezone(IST).date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def _coerce_int_paise(value) -> int:
    try:
        return int(paise(Decimal(str(value).strip())))
    except (InvalidOperation, ValueError, TypeError, ArithmeticError) as exc:
        raise PipelineError(f"Unusable price value {value!r}") from exc


class DailyPipeline:
    """Isolated daily-history store with incremental, auditable updates."""

    def __init__(self, db_path: Optional[Path] = None, *, read_only: bool = False,
                 session_day: Optional[Callable[[date], bool]] = None):
        self.db_path = Path(db_path) if db_path else DEFAULT_DB
        self.read_only = read_only
        self.session_day = session_day or NSE_CALENDAR.is_historical_trading_day
        self._lock = threading.RLock()
        if not read_only:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._init_schema()

    # ------------------------------------------------------------- plumbing
    def _connect(self) -> sqlite3.Connection:
        target = self.db_path.resolve().as_uri() + "?mode=ro" if self.read_only else self.db_path
        conn = sqlite3.connect(target, uri=self.read_only, timeout=30)
        try:
            conn.row_factory = sqlite3.Row
            if not self.read_only:
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
        except BaseException:
            conn.close()
            raise
        return conn

    def _open(self):
        """Connection context manager that always releases the file handle.

        ``with sqlite3.connect(...)`` only commits/rolls back; it never closes.
        On Windows an unclosed handle keeps the file locked and blocks temp-dir
        cleanup, so connections are closed explicitly.
        """
        outer = self

        class _Ctx:
            def __init__(self):
                self.conn = None

            def __enter__(self):
                self.conn = outer._connect()
                return self.conn

            def __exit__(self, exc_type, exc, tb):
                try:
                    if exc_type is None:
                        self.conn.commit()
                    else:
                        self.conn.rollback()
                finally:
                    self.conn.close()
                return False

        return _Ctx()

    def _init_schema(self) -> None:
        with self._lock, self._open() as conn:
            conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            row = conn.execute(
                "SELECT value FROM pipeline_meta WHERE key='schema_version'").fetchone()
            version = int(row["value"]) if row is not None else 1
            if version > SCHEMA_VERSION:
                raise PipelineError(f"Unsupported daily pipeline schema version {version}.")
            if version == 1:
                conn.execute("ALTER TABLE corporate_actions ADD COLUMN available_on TEXT")
                conn.execute("""
                    UPDATE instrument_identity AS identity
                    SET valid_to = (
                        SELECT MIN(later.valid_from)
                        FROM instrument_identity AS later
                        WHERE later.token = identity.token AND later.valid_from > identity.valid_from
                    )
                """)
                conn.execute(
                    "INSERT OR REPLACE INTO pipeline_meta (key, value) VALUES ('schema_version', ?)",
                    (str(SCHEMA_VERSION),))

    # ---------------------------------------------------------- high-water
    def high_water_mark(self, token: Optional[str] = None) -> Optional[str]:
        """Latest stored session, globally or for one token."""
        with self._lock, self._open() as conn:
            if token:
                row = conn.execute(
                    "SELECT MAX(trade_date) AS d FROM daily_ohlcv WHERE token=?",
                    (token,)).fetchone()
            else:
                row = conn.execute(
                    "SELECT MAX(trade_date) AS d FROM daily_ohlcv").fetchone()
            return row["d"] if row and row["d"] else None

    # -------------------------------------------------------------- ingest
    def ingest(self, rows: Iterable[Mapping], *, source: str,
               as_of: Optional[date] = None, resume: bool = False,
               actions: Iterable[Mapping] = (), strict: bool = False) -> IngestResult:
        """Ingest daily rows, validating and de-duplicating them.

        ``resume=True`` skips sessions at or before the stored high-water mark
        for each token, which makes an interrupted import safe to re-run.
        ``strict=True`` validates existing rows and actions in the same
        transaction so late gaps can be filled without accepting revisions.
        """
        if strict and resume:
            raise PipelineError("Strict imports must check existing rows before skipping them.")
        now = datetime.now(timezone.utc)
        run_id = uuid4().hex
        result = IngestResult(run_id=run_id, source=source)
        rejections: list[str] = []
        last_session: Optional[str] = None
        seen_pairs: set[tuple[str, str]] = set()

        with self._lock, self._open() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                "INSERT INTO dataset_runs (run_id, source, started_at, status) "
                "VALUES (?, ?, ?, 'running')",
                (run_id, source, now.isoformat()))

            hwm = {} if resume else None
            if resume:
                for row in conn.execute("SELECT token, MAX(trade_date) AS d "
                                        "FROM daily_ohlcv GROUP BY token"):
                    hwm[row["token"]] = row["d"]

            for raw in rows:
                result.rows_seen += 1
                try:
                    token = str(raw["token"]).strip()
                    trade_date = _coerce_date(raw["trade_date"])
                    symbol = str(raw.get("symbol") or "").strip() or None

                    if not token:
                        raise PipelineError("missing token")
                    # Calendar reasons are reported before the as_of horizon so a
                    # future-dated holiday names the holiday rather than the horizon.
                    if not self.session_day(trade_date):
                        if trade_date.weekday() >= 5:
                            raise PipelineError(f"weekend session {trade_date.isoformat()}")
                        raise PipelineError(
                            f"exchange holiday {trade_date.isoformat()} "
                            f"({NSE_CALENDAR.holiday_name(trade_date)})")
                    if as_of is not None and trade_date > as_of:
                        raise PipelineError(
                            f"future session {trade_date.isoformat()} > as_of "
                            f"{as_of.isoformat()}")

                    day = trade_date.isoformat()
                    if hwm is not None and hwm.get(token) and day <= hwm[token]:
                        result.rows_skipped_duplicate += 1
                        continue
                    if not strict and (token, day) in seen_pairs:
                        result.rows_skipped_duplicate += 1
                        continue

                    o = _coerce_int_paise(raw["open"])
                    h = _coerce_int_paise(raw["high"])
                    lo = _coerce_int_paise(raw["low"])
                    c = _coerce_int_paise(raw["close"])
                    v = int(raw["volume"])
                    if not (o > 0 and c > 0 and lo > 0 and h >= lo and h >= max(o, c)
                            and lo <= min(o, c) and v >= 0):
                        raise PipelineError(f"inconsistent OHLCV for {token} {day}")

                    if strict:
                        existing = conn.execute(
                            "SELECT token FROM instrument_identity WHERE symbol=? AND series=? "
                            "AND valid_from=? AND token<>?",
                            (symbol, raw.get("series"), day, token)).fetchone()
                        if existing:
                            raise PipelineError("Conflicting instrument identity on the same session.")

                    conn.execute(
                        "INSERT OR IGNORE INTO daily_ohlcv "
                        "(token, trade_date, open_paise, high_paise, low_paise, "
                        " close_paise, volume, source, run_id, ingested_at) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (token, day, o, h, lo, c, v, source, run_id, now.isoformat()))
                    if conn.execute("SELECT changes()").fetchone()[0] == 0:
                        if strict:
                            stored = conn.execute(
                                "SELECT open_paise, high_paise, low_paise, close_paise, volume, "
                                "i.symbol, i.isin, i.series FROM daily_ohlcv d "
                                "LEFT JOIN instrument_identity i ON i.token=d.token AND i.valid_from=d.trade_date "
                                "WHERE d.token=? AND d.trade_date=?", (token, day)).fetchone()
                            if tuple(stored) != (o, h, lo, c, v, symbol, raw.get("isin"), raw.get("series")):
                                raise PipelineError("Conflicting daily bar or identity on reimport.")
                        result.rows_skipped_duplicate += 1
                        continue

                    if symbol:
                        self._record_identity(conn, token, symbol,
                                              raw.get("isin"), raw.get("series"), trade_date)

                    result.rows_accepted += 1
                    seen_pairs.add((token, day))
                    if last_session is None or day > last_session:
                        last_session = day
                except PipelineError as exc:
                    if strict:
                        raise
                    result.rows_rejected += 1
                    if len(rejections) < 500:
                        rejections.append(str(exc))
                except (KeyError, ValueError, TypeError) as exc:
                    if strict:
                        raise PipelineError("Malformed daily bar.") from None
                    result.rows_rejected += 1
                    if len(rejections) < 500:
                        rejections.append(f"malformed row: {type(exc).__name__}")

            for action in actions:
                self._store_action(conn, source=source, strict=strict, **action)
            result.rejections = rejections
            result.last_session = last_session
            result.resume_token = last_session
            conn.execute(
                "UPDATE dataset_runs SET finished_at=?, status='complete', rows_seen=?, "
                "rows_accepted=?, rows_rejected=?, rows_skipped_duplicate=?, "
                "last_session=?, resume_token=? WHERE run_id=?",
                (now.isoformat(), result.rows_seen, result.rows_accepted,
                 result.rows_rejected, result.rows_skipped_duplicate,
                 last_session, last_session, run_id))
        return result

    @staticmethod
    def _record_identity(conn: sqlite3.Connection, token: str, symbol: str,
                         isin, series, trade_date: date) -> None:
        day = trade_date.isoformat()
        successor = conn.execute(
            "SELECT MIN(valid_from) FROM instrument_identity WHERE token=? AND valid_from>?",
            (token, day)).fetchone()[0]
        conn.execute(
            "UPDATE instrument_identity SET valid_to=? WHERE token=? AND valid_from<? "
            "AND (valid_to IS NULL OR valid_to>?)",
            (day, token, day, day))
        conn.execute(
            "INSERT OR IGNORE INTO instrument_identity "
            "(token, symbol, isin, series, valid_from, valid_to) VALUES (?,?,?,?,?,?)",
            (token, symbol, isin, series or "EQ", day, successor))

    # ----------------------------------------------------- corporate actions
    def record_corporate_action(self, *, token: str, kind: str, numerator: int,
                                denominator: int, effective_date, source: str,
                                available_on: Optional[date] = None) -> str:
        with self._lock, self._open() as conn:
            return self._store_action(conn, token=token, kind=kind, numerator=numerator,
                                      denominator=denominator, effective_date=effective_date,
                                      source=source, available_on=available_on)

    def _store_action(self, conn, *, token, kind, numerator, denominator,
                      effective_date, source, available_on, strict=False):
        if kind not in ("split", "bonus", "dividend"):
            raise PipelineError(f"Unsupported corporate action kind {kind!r}")
        if numerator < 1 or denominator < 1:
            raise PipelineError("Corporate action ratio must be positive.")
        day = _coerce_date(effective_date)
        if not self.session_day(day):
            raise PipelineError(
                f"Corporate action effective date {day.isoformat()} is not a trading day.")
        action_id = hashlib.sha256(
            f"{token}:{kind}:{numerator}/{denominator}:{day.isoformat()}".encode()
        ).hexdigest()[:16]
        now = datetime.now(timezone.utc)
        known_day = _coerce_date(available_on) if available_on is not None else now.astimezone(IST).date()
        if strict and conn.execute(
                "SELECT 1 FROM corporate_actions WHERE token=? AND kind=? AND effective_date=? AND action_id<>?",
                (token, kind, day.isoformat(), action_id)).fetchone():
            raise PipelineError("Conflicting corporate action on reimport.")
        conn.execute(
            "INSERT OR IGNORE INTO corporate_actions "
            "(action_id, token, kind, ratio_numerator, ratio_denominator, "
            " effective_date, source, ingested_at, available_on) VALUES (?,?,?,?,?,?,?,?,?)",
            (action_id, token, kind, numerator, denominator,
             day.isoformat(), source, now.isoformat(), known_day.isoformat()))
        return action_id

    @staticmethod
    def _actions(conn: sqlite3.Connection, token: str, start: str, horizon: str):
        return conn.execute(
            "SELECT effective_date, ratio_numerator, ratio_denominator FROM corporate_actions "
            "WHERE token=? AND kind IN ('split','bonus') AND effective_date>? AND effective_date<=? "
            "AND COALESCE(available_on, date(ingested_at, '+330 minutes'))<=? "
            "ORDER BY effective_date DESC, action_id",
            (token, start, horizon, horizon)).fetchall()

    def adjustment_factor(self, token: str, on_or_before: date, *,
                          as_of: Optional[date] = None) -> Decimal:
        """Return the factor supported by actions effective and known by the horizon."""
        day = _coerce_date(on_or_before)
        horizon = day if as_of is None else _coerce_date(as_of)
        if horizon < day:
            raise PipelineError("The adjustment horizon precedes the price date.")
        factor = Decimal(1)
        with self._lock, self._open() as conn:
            for action in self._actions(conn, token, day.isoformat(), horizon.isoformat()):
                factor *= Decimal(action["ratio_denominator"]) / Decimal(action["ratio_numerator"])
        return factor

    # ------------------------------------------------------------- queries
    def load_daily(self, token: str, start: date, end: date, *,
                   apply_actions: bool = True) -> list[tuple]:
        """Return daily OHLC in paise, adjusted to the end-date research horizon."""
        start_s, end_s = _coerce_date(start).isoformat(), _coerce_date(end).isoformat()
        with self._lock, self._open() as conn:
            conn.execute("BEGIN")
            rows = conn.execute(
                "SELECT trade_date, open_paise, high_paise, low_paise, close_paise, volume "
                "FROM daily_ohlcv WHERE token=? AND trade_date BETWEEN ? AND ? "
                "ORDER BY trade_date DESC", (token, start_s, end_s)).fetchall()
            actions = self._actions(conn, token, start_s, end_s) if apply_actions else []

        out = []
        factor = Decimal(1)
        next_action = 0
        for row in rows:
            while next_action < len(actions) and actions[next_action]["effective_date"] > row["trade_date"]:
                action = actions[next_action]
                factor *= Decimal(action["ratio_denominator"]) / Decimal(action["ratio_numerator"])
                next_action += 1
            prices = [row[column] for column in ("open_paise", "high_paise", "low_paise", "close_paise")]
            if factor != 1:
                prices = [max(1, int((price * factor).quantize(Decimal("1"), rounding="ROUND_HALF_UP")))
                          for price in prices]
            out.append((row["trade_date"], *prices, row["volume"]))
        return list(reversed(out))

    def identity_as_of(self, token: str, on: date) -> Optional[dict]:
        day = _coerce_date(on).isoformat()
        with self._lock, self._open() as conn:
            row = conn.execute(
                "SELECT symbol, isin, series, valid_from, valid_to FROM instrument_identity "
                "WHERE token=? AND valid_from<=? AND (valid_to IS NULL OR valid_to>?) "
                "ORDER BY valid_from DESC LIMIT 1", (token, day, day)).fetchone()
        return dict(row) if row else None

    def observed_identities(self, start: date, end: date) -> list[dict]:
        """Return identities from the observation date, without projecting them onto gaps."""
        with self._lock, self._open() as conn:
            rows = conn.execute(
                "SELECT i.token, i.symbol, i.isin, i.series, d.trade_date "
                "FROM daily_ohlcv d JOIN instrument_identity i "
                "ON i.token=d.token AND i.valid_from=d.trade_date "
                "WHERE d.trade_date BETWEEN ? AND ? ORDER BY d.trade_date, i.token",
                (start.isoformat(), end.isoformat())).fetchall()
        return [dict(row) for row in rows]

    def metadata(self, key: str) -> Optional[str]:
        with self._lock, self._open() as conn:
            row = conn.execute("SELECT value FROM pipeline_meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def record_metadata(self, key: str, value: str) -> None:
        with self._lock, self._open() as conn:
            conn.execute("INSERT INTO pipeline_meta (key, value) VALUES (?, ?)", (key, value))

    def coverage(self, tokens: Sequence[str], start: date, end: date) -> dict:
        """Freshness and missing-data report against the verified calendar."""
        expected = []
        day = _coerce_date(start)
        last = _coerce_date(end)
        while day <= last:
            if self.session_day(day):
                expected.append(day.isoformat())
            day += timedelta(days=1)

        stored: dict[str, set] = {}
        if tokens:
            marks = ",".join("?" * len(tokens))
            with self._lock, self._open() as conn:
                for row in conn.execute(
                        f"SELECT token, trade_date FROM daily_ohlcv "
                        f"WHERE token IN ({marks}) AND trade_date BETWEEN ? AND ?",
                        (*tokens, expected[0] if expected else "", expected[-1] if expected else "")):
                    stored.setdefault(row["token"], set()).add(row["trade_date"])

        per_token = {}
        total_expected = total_present = 0
        for token in tokens:
            have = stored.get(token, set())
            missing = [d for d in expected if d not in have]
            total_expected += len(expected)
            total_present += len(have & set(expected))
            per_token[token] = {
                "sessions_expected": len(expected),
                "sessions_present": len(have & set(expected)),
                "missing_count": len(missing),
                "missing_sessions": missing[:50],
                "last_session": max(have) if have else None,
                "fresh": bool(have) and max(have) == (expected[-1] if expected else None),
            }
        stale = sum(1 for v in per_token.values() if not v["fresh"])
        return {
            "window_start": expected[0] if expected else None,
            "window_end": expected[-1] if expected else None,
            "sessions_expected": len(expected),
            "tokens": len(tokens),
            "tokens_with_data": sum(1 for v in per_token.values() if v["sessions_present"]),
            "tokens_fresh": sum(1 for v in per_token.values() if v["fresh"]),
            "tokens_stale": stale,
            "cells_expected": total_expected,
            "cells_present": total_present,
            "cells_missing": total_expected - total_present,
            "coverage_percentage": round(total_present / total_expected * 100.0, 2)
            if total_expected else 0.0,
            "per_token": per_token,
        }

    def record_gaps(self, tokens: Sequence[str], start: date, end: date) -> int:
        """Persist detected gaps so a later run can retry exactly those cells."""
        report = self.coverage(tokens, start, end)
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with self._lock, self._open() as conn:
            for token, info in report["per_token"].items():
                for day in info["missing_sessions"]:
                    cur = conn.execute(
                        "INSERT OR IGNORE INTO data_gaps (token, trade_date, detected_at, reason) "
                        "VALUES (?,?,?,?)", (token, day, now, "missing_session"))
                    count += cur.rowcount if cur.rowcount > 0 else 0
        return count

    def runs(self, limit: int = 20) -> list[dict]:
        with self._lock, self._open() as conn:
            rows = conn.execute(
                "SELECT * FROM dataset_runs ORDER BY started_at DESC LIMIT ?",
                (int(limit),)).fetchall()
        return [dict(r) for r in rows]

    def stats(self) -> dict:
        with self._lock, self._open() as conn:
            tokens = conn.execute("SELECT COUNT(DISTINCT token) AS n FROM daily_ohlcv").fetchone()["n"]
            rows = conn.execute("SELECT COUNT(*) AS n FROM daily_ohlcv").fetchone()["n"]
            span = conn.execute(
                "SELECT MIN(trade_date) AS a, MAX(trade_date) AS b FROM daily_ohlcv").fetchone()
            size = self.db_path.stat().st_size if self.db_path.exists() else 0
        return {
            "db_path": str(self.db_path),
            "size_bytes": size,
            "distinct_tokens": tokens,
            "rows": rows,
            "first_session": span["a"],
            "last_session": span["b"],
        }
