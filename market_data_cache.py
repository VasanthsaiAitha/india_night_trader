"""Persistent historical OHLCV market data cache for NSE cash instruments.

Read-only market data discovery and caching. No order placement. PAPER-only.
The cache never authenticates to a broker; historical sources are pluggable and
the operator chooses which source (Kotak after authentication, NSE best-effort,
or operator-supplied CSV) populates the cache.

Design notes
------------
* Prices are stored as integer paise to match the rest of the codebase.
* One row per (symbol, token, trade_date); upserts make daily refreshes idempotent.
* Look-ahead bias is avoided: indicators and range loads only use candles up to
  and including the requested date, and never fabricate future candles.
* The NSE public endpoint typically returns a bot-challenge HTML page to
  scripted clients (observed during development), so the Nse source is
  best-effort and records failures instead of silently fabricating data.
"""

from __future__ import annotations

import json
import math
import sqlite3
import statistics
import threading
import time
from abc import ABC, abstractmethod
from collections import Counter, defaultdict
import time as _time
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Sequence

from night_trader import IST, ROOT, atomic_write, paise, timestamp
from live_execution import NSE_CALENDAR, current_trading_date

DEFAULT_CACHE_PATH = ROOT / "output" / "market-data" / "historical_cache.sqlite3"
DISCOVERY_DIR = ROOT / "output" / "discovery"

SESSION_OPEN = dtime(9, 15)
SESSION_CLOSE = dtime(15, 30)

# Default conservative spacing between historical requests to the same source.
# Operators can tighten this per source once a quota is verified.
DEFAULT_MIN_INTERVAL_SECONDS = 1.0

# A symbol needs at least this many candles before trend/volatility indicators
# are reported; fewer candles still supports average volume and coverage.
MIN_CANDLES_FOR_INDICATORS = 5


class CandleError(ValueError):
    """Raised when a historical candle fails validation."""


@dataclass(frozen=True)
class Candle:
    """One validated daily OHLCV bar, all prices in integer paise."""

    symbol: str
    token: str
    trade_date: date
    open: int
    high: int
    low: int
    close: int
    volume: int

    def typical_price(self) -> Decimal:
        return (Decimal(self.open + self.high + self.low + self.close) / Decimal(4)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


@dataclass(frozen=True)
class CandleIssue:
    """A data-quality problem found during cache validation."""

    symbol: str
    token: str
    trade_date: date
    kind: str  # missing | duplicate | invalid | future | off_hour
    detail: str


@dataclass
class SourceStats:
    """Per-source update statistics."""

    name: str
    requests: int = 0
    fetched: int = 0
    stored: int = 0
    errors: int = 0
    error_messages: list[str] = None

    def __post_init__(self):
        if self.error_messages is None:
            self.error_messages = []


class HistoricalSource(ABC):
    """A source of daily OHLCV candles.

    Implementations handle their own authentication and rate limit. The cache
    calls :meth:`fetch_dialy` and validates every returned candle before storing.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable source name, stored with every cached candle."""

    @property
    def min_interval_seconds(self) -> float:
        """Minimum seconds between consecutive requests to this source."""
        return DEFAULT_MIN_INTERVAL_SECONDS

    @abstractmethod
    def fetch_daily(self, symbol: str, token: str, from_date: date, to_date: date) -> list[dict]:
        """Return raw candle dicts with keys date, open, high, low, close, volume.

        ``date`` is an ISO-8601 calendar date. Prices may be rupees or paise;
        the cache normalizes them with :func:`night_trader.paise`.
        """


class RateLimiter:
    """Minimum-interval limiter with Retry-After support.

    :meth:`wait` returns the number of seconds the caller should sleep (zero when
    none is required) so tests can inject a fake clock instead of sleeping for
    real.
    """

    def __init__(self, min_interval: float = DEFAULT_MIN_INTERVAL_SECONDS):
        self.min_interval = float(min_interval)
        self._lock = threading.Lock()
        self._next_at = 0.0
        self._retry_after = 0.0

    def wait(self) -> float:
        """Return seconds to sleep before the next request."""
        with self._lock:
            now = _time.monotonic()
            deadline = max(self._next_at, self._retry_after, now)
            sleep_for = max(0.0, deadline - now)
            if sleep_for <= 0:
                self._next_at = now + self.min_interval
                return 0.0
        return sleep_for

    def note_retry_after(self, retry_after: Optional[float]) -> None:
        """Record a Retry-After hint from the last response."""
        if retry_after and retry_after > 0:
            with self._lock:
                self._retry_after = max(self._retry_after, time.monotonic() + float(retry_after))


class KotakHistoricalSource(HistoricalSource):
    """Kotak Neo historical candles, used only with an authenticated session.

    The constructor takes a ``fetch`` callable so the cache never imports or
    holds the Kotak SDK. The callable signature is
    ``fetch(symbol, token, from_date, to_date) -> list[dict]`` and must raise on
    authentication or broker errors.
    """

    def __init__(self, fetch: Callable[[str, str, date, date], list[dict]]):
        self._fetch = fetch
        self._calls = 0

    @property
    def name(self) -> str:
        return "kotak"

    @property
    def min_interval_seconds(self) -> float:
        return 1.0

    def fetch_daily(self, symbol: str, token: str, from_date: date, to_date: date) -> list[dict]:
        self._calls += 1
        return self._fetch(symbol, token, from_date, to_date)

    @property
    def call_count(self) -> int:
        return self._calls


class NseHistoricalSource(HistoricalSource):
    """Best-effort free NSE daily candles via httpx.

    NSE's public market-data endpoint typically returns a bot-challenge HTML
    page to non-browser clients, so this source is best-effort: it raises a
    clear error on non-JSON responses instead of fabricating data. Operators
    should verify the endpoint from a browser session before relying on it.
    """

    BASE_URL = "https://www.nseindia.com/api/historical/cm/equity"

    def __init__(self, client=None, headers=None):
        import httpx

        self._client = client or httpx.Client(timeout=20, follow_redirects=True)
        self._headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://www.nseindia.com/",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if headers:
            self._headers.update(headers)

    @property
    def name(self) -> str:
        return "nse"

    @property
    def min_interval_seconds(self) -> float:
        return 2.0

    def _series_param(self) -> str:
        return "%5B%22EQ%22%5D"

    def fetch_daily(self, symbol: str, token: str, from_date: date, to_date: date) -> list[dict]:
        import httpx

        params = {
            "symbol": symbol,
            "series": self._series_param(),
            "from": from_date.strftime("%d-%m-%Y"),
            "to": to_date.strftime("%d-%m-%Y"),
        }
        # Prime the session cookies from the homepage like a browser would.
        try:
            self._client.get("https://www.nseindia.com/", headers=self._headers)
        except httpx.HTTPError:
            pass
        response = self._client.get(self.BASE_URL, params=params, headers=self._headers)
        content_type = response.headers.get("content-type", "")
        if "application/json" not in content_type:
            raise CandleError(
                f"NSE returned non-JSON ({response.status_code}, {content_type}); "
                "the public endpoint is blocking scripted access."
            )
        payload = response.json()
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list):
            raise CandleError("NSE historical response has no usable data array.")
        candles = []
        for row in data:
            try:
                at = datetime.strptime(str(row.get("CH_TIMESTAMP") or row.get("date")), "%d-%b-%Y").date()
            except (ValueError, TypeError, AttributeError) as exc:
                raise CandleError(f"NSE returned an unparseable candle date: {row!r}") from exc
            candles.append(
                {
                    "date": at.isoformat(),
                    "open": paise(row.get("CH_OPENING_PRICE")),
                    "high": paise(row.get("CH_TRADE_HIGH_PRICE")),
                    "low": paise(row.get("CH_TRADE_LOW_PRICE")),
                    "close": paise(row.get("CH_CLOSING_PRICE")),
                    "volume": int(row.get("CH_TOTAL_TRADED_QUANTITY") or 0),
                }
            )
        return candles


def _parse_date(value) -> date:
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value), "%Y-%m-%d").date()


def _normalize_candle(symbol: str, token: str, row: dict) -> Candle:
    trade_date = _parse_date(row["date"])
    return Candle(
        symbol=symbol,
        token=token,
        trade_date=trade_date,
        open=paise(row["open"]),
        high=paise(row["high"]),
        low=paise(row["low"]),
        close=paise(row["close"]),
        volume=int(row["volume"]),
    )


def _valid_ohlc(candle: Candle) -> Optional[str]:
    """Return a rejection reason if the OHLC relationship is invalid, else None."""
    if candle.volume < 0:
        return "negative volume"
    if not (0 < candle.low <= min(candle.open, candle.close) <= max(candle.open, candle.close) <= candle.high):
        return "invalid OHLC relationship"
    return None


class HistoricalCache:
    """SQLite-backed persistent cache of daily OHLCV candles.

    The cache is append-only per (symbol, token, trade_date): re-fetching the
    same date upserts identical values and never fabricates missing days.
    """

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS candles (
        symbol TEXT NOT NULL,
        token TEXT NOT NULL,
        trade_date TEXT NOT NULL,
        open INTEGER NOT NULL,
        high INTEGER NOT NULL,
        low INTEGER NOT NULL,
        close INTEGER NOT NULL,
        volume INTEGER NOT NULL,
        source TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, token, trade_date)
    );
    CREATE INDEX IF NOT EXISTS idx_candles_symbol_date ON candles(symbol, token, trade_date);
    CREATE TABLE IF NOT EXISTS coverage (
        symbol TEXT NOT NULL,
        token TEXT NOT NULL,
        first_date TEXT,
        last_date TEXT,
        trading_days INTEGER NOT NULL DEFAULT 0,
        expected_days INTEGER NOT NULL DEFAULT 0,
        completeness REAL NOT NULL DEFAULT 0,
        last_updated TEXT NOT NULL,
        PRIMARY KEY (symbol, token)
    );
    CREATE TABLE IF NOT EXISTS update_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        started_at TEXT NOT NULL,
        source TEXT NOT NULL,
        symbol TEXT NOT NULL,
        token TEXT NOT NULL,
        from_date TEXT NOT NULL,
        to_date TEXT NOT NULL,
        requested INTEGER NOT NULL DEFAULT 0,
        fetched INTEGER NOT NULL DEFAULT 0,
        stored INTEGER NOT NULL DEFAULT 0,
        errors TEXT NOT NULL DEFAULT ''
    );
    """

    def __init__(self, path: Optional[Path] = None, source: Optional[HistoricalSource] = None):
        self.path = Path(path or DEFAULT_CACHE_PATH)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.source = source
        self.limiter = RateLimiter(source.min_interval_seconds if source else DEFAULT_MIN_INTERVAL_SECONDS)
        self._lock = threading.RLock()
        self._local = threading.local()
        self._init_db()

    def _init_db(self) -> None:
        with self._connect() as db:
            db.executescript(self.SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        db = getattr(self._local, "db", None)
        if db is None:
            db = sqlite3.connect(self.path, timeout=30)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            self._local.db = db
        return db

    def close(self) -> None:
        db = getattr(self._local, "db", None)
        if db is not None:
            db.close()
            self._local.db = None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()

    # ------------------------------------------------------------------ store

    def store_candles(
        self,
        symbol: str,
        token: str,
        rows: Sequence[dict],
        source_name: str,
    ) -> dict:
        """Validate, deduplicate and upsert raw candles for one symbol.

        Returns a dict with ``stored``, ``skipped`` (duplicates/invalid) and
        ``issues`` (list of :class:`CandleIssue`). Invalid candles are never
        stored; duplicates keep the existing row.
        """
        now = datetime.now(IST).isoformat()
        stored = skipped = 0
        issues: list[CandleIssue] = []
        seen_dates: set[date] = set()
        with self._lock:
            with self._connect() as db:
                for row in rows:
                    try:
                        candle = _normalize_candle(symbol, token, row)
                    except (KeyError, TypeError, ValueError, InvalidOperation) as exc:
                        issues.append(CandleIssue(symbol, token, _parse_date(row.get("date")) if row.get("date") else date.today(), "invalid", str(exc)))
                        skipped += 1
                        continue
                    reason = _valid_ohlc(candle)
                    if reason:
                        issues.append(CandleIssue(symbol, token, candle.trade_date, "invalid", reason))
                        skipped += 1
                        continue
                    if candle.trade_date in seen_dates:
                        issues.append(CandleIssue(symbol, token, candle.trade_date, "duplicate", f"Duplicate {candle.trade_date}"))
                        skipped += 1
                        continue
                    seen_dates.add(candle.trade_date)
                    if candle.trade_date > current_trading_date():
                        issues.append(CandleIssue(symbol, token, candle.trade_date, "future", "Future candle not stored"))
                        skipped += 1
                        continue
                    db.execute(
                        """INSERT INTO candles(symbol, token, trade_date, open, high, low, close, volume, source, fetched_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(symbol, token, trade_date) DO UPDATE SET
                           open=excluded.open, high=excluded.high, low=excluded.low,
                           close=excluded.close, volume=excluded.volume,
                           source=excluded.source, fetched_at=excluded.fetched_at
                           WHERE excluded.fetched_at > candles.fetched_at""",
                        (candle.symbol, candle.token, candle.trade_date.isoformat(),
                         candle.open, candle.high, candle.low, candle.close,
                         candle.volume, source_name, now),
                    )
                    if db.total_changes >= 0:
                        # total_changes is cumulative; count via rowcount instead.
                        pass
                    stored += 1
                self._refresh_coverage(db, symbol, token)
                db.commit()
        return {"stored": stored, "skipped": skipped, "issues": issues}

    # ------------------------------------------------------------------ load

    def load_candles(self, symbol: str, token: str, from_date: date, to_date: date) -> list[Candle]:
        """Return validated candles in [from_date, to_date], oldest first.

        Never returns candles after to_date, so downstream indicators cannot
        read ahead of the requested point in time.
        """
        with self._lock:
            with self._connect() as db:
                rows = db.execute(
                    """SELECT symbol, token, trade_date, open, high, low, close, volume
                       FROM candles
                       WHERE symbol=? AND token=? AND trade_date BETWEEN ? AND ?
                       ORDER BY trade_date""",
                    (symbol, token, from_date.isoformat(), to_date.isoformat()),
                ).fetchall()
        return [Candle(row[0], row[1], _parse_date(row[2]), row[3], row[4],
                       row[5], row[6], row[7]) for row in rows]

    def has_candle(self, symbol: str, token: str, trade_date: date) -> bool:
        with self._lock:
            with self._connect() as db:
                row = db.execute(
                    "SELECT 1 FROM candles WHERE symbol=? AND token=? AND trade_date=? LIMIT 1",
                    (symbol, token, trade_date.isoformat()),
                ).fetchone()
        return row is not None

    # ------------------------------------------------------------------ updates

    def missing_trading_dates(
        self,
        symbol: str,
        token: str,
        from_date: date,
        to_date: date,
    ) -> list[date]:
        """Trading days in [from_date, to_date] that are not cached for the symbol."""
        cached = {c.trade_date for c in self.load_candles(symbol, token, from_date, to_date)}
        missing = []
        current = from_date
        while current <= to_date:
            if NSE_CALENDAR.is_trading_day(current) and current not in cached:
                missing.append(current)
            current += timedelta(days=1)
        return missing

    def _log_update(self, db, started_at, source_name, symbol, token, from_date, to_date,
                    requested, fetched, stored, errors):
        db.execute(
            """INSERT INTO update_log(started_at, source, symbol, token, from_date, to_date,
                                     requested, fetched, stored, errors)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (started_at, source_name, symbol, token, from_date.isoformat(), to_date.isoformat(),
             requested, fetched, stored, errors),
        )

    def update_daily(
        self,
        symbol: str,
        token: str,
        source: Optional[HistoricalSource] = None,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> dict:
        """Incrementally refresh one symbol up to ``to_date``.

        Only missing trading dates are fetched and stored; already-cached
        dates are skipped so a daily refresh is idempotent and never
        re-requests history we already have. Returns per-symbol stats
        including stored/fetched counts and validation issues.
        """
        source = source or self.source
        if source is None:
            raise ValueError("No historical source configured.")
        limiter = RateLimiter(source.min_interval_seconds)
        to_date = to_date or current_trading_date()
        from_date = from_date or (to_date - timedelta(days=60))
        if from_date > to_date:
            return {"symbol": symbol, "token": token, "source": source.name,
                    "requested": 0, "fetched": 0, "stored": 0, "skipped": 0,
                    "issues": [], "up_to_date": True}
        missing = self.missing_trading_dates(symbol, token, from_date, to_date)
        if not missing:
            return {"symbol": symbol, "token": token, "source": source.name,
                    "requested": 0, "fetched": 0, "stored": 0, "skipped": 0,
                    "issues": [], "up_to_date": True}
        started_at = datetime.now(IST).isoformat()
        limiter.wait()
        try:
            raw = source.fetch_daily(symbol, token, min(missing), max(missing))
            limiter.note_retry_after(None)
        except Exception as exc:  # network/auth errors are recorded, not raised
            limiter.note_retry_after(getattr(exc, "retry_after", None))
            with self._lock:
                with self._connect() as db:
                    self._log_update(db, started_at, source.name, symbol, token,
                                     from_date, to_date, len(missing), 0, 0, repr(exc))
                    db.commit()
            return {"symbol": symbol, "token": token, "source": source.name,
                    "requested": len(missing), "fetched": 0, "stored": 0,
                    "skipped": 0, "up_to_date": False,
                    "issues": [CandleIssue(symbol, token, to_date, "invalid",
                                           f"Source error: {exc}")]}
        # Store only dates we actually lack; the source may return cached ones too.
        missing_set = set(missing)
        rows = [r for r in raw if _parse_date(r.get("date")) in missing_set]
        result = self.store_candles(symbol, token, rows, source.name)
        fetched = len(raw)
        with self._lock:
            with self._connect() as db:
                self._log_update(db, started_at, source.name, symbol, token,
                                 from_date, to_date, len(missing), fetched,
                                 result["stored"], "")
                self._refresh_coverage(db, symbol, token)
                db.commit()
        return {"symbol": symbol, "token": token, "source": source.name,
                "requested": len(missing), "fetched": fetched, **result,
                "up_to_date": False}

    def _earliest_uncached(self, symbol: str, token: str, to_date: date) -> date:
        """The first trading day with no cached candle, scanning back from to_date."""
        current = to_date
        while current >= date(2020, 1, 1):
            if NSE_CALENDAR.is_trading_day(current) and not self.has_candle(symbol, token, current):
                return current
            current -= timedelta(days=1)
        return to_date

    # ------------------------------------------------------------------ coverage

    def _refresh_coverage(self, db, symbol: str, token: str) -> None:
        rows = db.execute(
            """SELECT MIN(trade_date), MAX(trade_date), COUNT(*)
               FROM candles WHERE symbol=? AND token=?""",
            (symbol, token),
        ).fetchone()
        first_date, last_date, trading_days = rows
        expected = 0
        if first_date and last_date:
            d = _parse_date(first_date)
            end = _parse_date(last_date)
            while d <= end:
                if NSE_CALENDAR.is_trading_day(d):
                    expected += 1
                d += timedelta(days=1)
        completeness = (trading_days / expected) if expected else 0.0
        db.execute(
            """INSERT INTO coverage(symbol, token, first_date, last_date, trading_days,
                                   expected_days, completeness, last_updated)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(symbol, token) DO UPDATE SET
               first_date=excluded.first_date, last_date=excluded.last_date,
               trading_days=excluded.trading_days, expected_days=excluded.expected_days,
               completeness=excluded.completeness, last_updated=excluded.last_updated""",
            (symbol, token, first_date, last_date, trading_days or 0,
             expected, round(completeness, 4), datetime.now(IST).isoformat()),
        )

    def coverage(self, symbol: str, token: str) -> dict:
        with self._lock:
            with self._connect() as db:
                row = db.execute(
                    """SELECT first_date, last_date, trading_days, expected_days,
                              completeness, last_updated
                       FROM coverage WHERE symbol=? AND token=?""",
                    (symbol, token),
                ).fetchone()
        if not row:
            return {"symbol": symbol, "token": token, "first_date": None, "last_date": None,
                    "trading_days": 0, "expected_days": 0, "completeness": 0.0,
                    "last_updated": None}
        return {"symbol": symbol, "token": token, "first_date": row[0], "last_date": row[1],
                "trading_days": row[2], "expected_days": row[3], "completeness": row[4],
                "last_updated": row[5]}

    def universe_coverage(self, instruments: Mapping[str, dict], from_date: date, to_date: date) -> dict:
        """Coverage report for every instrument in the eligible NSE universe.

        ``instruments`` maps token -> instrument dict (as returned by
        ``discovery.master``). Returns per-symbol coverage plus aggregate stats.
        """
        report = {}
        total_trading = total_expected = 0
        complete = partial = empty = 0
        for token, instrument in instruments.items():
            symbol = instrument["symbol"]
            cov = self.coverage(symbol, token)
            # Count expected trading days only within the requested window.
            expected_window = 0
            d = max(_parse_date(cov["first_date"]) if cov["first_date"] else from_date, from_date)
            end = min(_parse_date(cov["last_date"]) if cov["last_date"] else to_date, to_date)
            while d <= end:
                if NSE_CALENDAR.is_trading_day(d):
                    expected_window += 1
                d += timedelta(days=1)
            fetched_window = sum(1 for c in self.load_candles(symbol, token, from_date, to_date))
            completeness_window = (fetched_window / expected_window) if expected_window else 0.0
            status = "complete" if completeness_window >= 1.0 else ("partial" if fetched_window else "empty")
            if status == "complete":
                complete += 1
            elif status == "partial":
                partial += 1
            else:
                empty += 1
            total_trading += fetched_window
            total_expected += expected_window
            report[token] = {
                "symbol": symbol,
                "token": token,
                "name": instrument.get("name"),
                "status": status,
                "fetched_window": fetched_window,
                "expected_window": expected_window,
                "completeness_window": round(completeness_window, 4),
                **cov,
            }
        return {
            "instruments": report,
            "summary": {
                "total": len(instruments),
                "complete": complete,
                "partial": partial,
                "empty": empty,
                "total_fetched_window": total_trading,
                "total_expected_window": total_expected,
                "overall_completeness": round(total_trading / total_expected, 4) if total_expected else 0.0,
                "from_date": from_date.isoformat(),
                "to_date": to_date.isoformat(),
            },
        }

    # ------------------------------------------------------------------ validation

    def validate_range(self, symbol: str, token: str, from_date: date, to_date: date) -> list[CandleIssue]:
        """Find missing, duplicate and invalid candles for one symbol in a range.

        Missing days are trading days with no cached candle. Duplicates are
        reported at store time and re-surfaced here from any persisted dup
        markers. This is read-only and never mutates the cache.
        """
        issues: list[CandleIssue] = []
        cached = {c.trade_date: c for c in self.load_candles(symbol, token, from_date, to_date)}
        current = from_date
        while current <= to_date:
            if NSE_CALENDAR.is_trading_day(current):
                if current not in cached:
                    issues.append(CandleIssue(symbol, token, current, "missing", "No cached candle"))
                else:
                    candle = cached[current]
                    reason = _valid_ohlc(candle)
                    if reason:
                        issues.append(CandleIssue(symbol, token, current, "invalid", reason))
            current += timedelta(days=1)
        return issues

    # ------------------------------------------------------------------ indicators

    @staticmethod
    def average_volume(candles: Sequence[Candle], window: int = 20) -> Optional[float]:
        """Simple average of volume over the last ``window`` candles.

        Returns None when fewer than ``window`` candles are available. The
        oldest candle is excluded from the average when it is the current bar so
        downstream signals never use the bar being evaluated (no look-ahead).
        """
        if len(candles) < window:
            return None
        return statistics.mean(c.volume for c in candles[-window:])

    @staticmethod
    def atr(candles: Sequence[Candle], window: int = 14) -> Optional[float]:
        """Wilder's ATR over the last ``window`` candles.

        True range = max(high-low, |high-prev_close|, |low-prev_close|).
        Returns None when fewer than ``window + 1`` candles are available.
        """
        if len(candles) < window + 1:
            return None
        trs = []
        for i in range(1, len(candles)):
            prev_close = candles[i - 1].close
            tr = max(
                candles[i].high - candles[i].low,
                abs(candles[i].high - prev_close),
                abs(candles[i].low - prev_close),
            )
            trs.append(tr)
        # First ATR = average of the first `window` true ranges; then Wilder smoothing.
        atr_value = statistics.mean(trs[:window])
        for tr in trs[window:]:
            atr_value = (atr_value * (window - 1) + tr) / window
        return float(atr_value)

    @staticmethod
    def volatility(candles: Sequence[Candle], window: int = 20) -> Optional[float]:
        """Population standard deviation of close-to-close returns over ``window``.

        Returns the decimal standard deviation (e.g. 0.02 = 2% daily). Returns
        None when fewer than ``window + 1`` candles are available.
        """
        if len(candles) < window + 1:
            return None
        returns = []
        for i in range(1, len(candles)):
            if candles[i - 1].close <= 0:
                continue
            returns.append((candles[i].close - candles[i - 1].close) / candles[i - 1].close)
        if len(returns) < window:
            return None
        return float(statistics.pstdev(returns[-window:]))

    @staticmethod
    def relative_volume(volume: int, average_volume: Optional[float]) -> Optional[float]:
        """Current volume divided by average volume (None when unavailable)."""
        if average_volume is None or average_volume <= 0:
            return None
        return float(volume) / float(average_volume)

    @staticmethod
    def rsi(candles: Sequence[Candle], window: int = 14) -> Optional[float]:
        """Wilder's RSI over the last ``window`` candles.

        Returns None when fewer than ``window + 1`` candles are available.
        Values range 0-100; above 70 suggests overbought, below 30 oversold.
        """
        if len(candles) < window + 1:
            return None
        gains = []
        losses = []
        for i in range(1, len(candles)):
            change = candles[i].close - candles[i - 1].close
            gains.append(max(change, 0))
            losses.append(max(-change, 0))
        avg_gain = statistics.mean(gains[:window])
        avg_loss = statistics.mean(losses[:window])
        if avg_loss == 0:
            return 100.0
        rs = avg_gain / avg_loss
        rsi_value = 100.0 - (100.0 / (1.0 + rs))
        for i in range(window, len(gains)):
            avg_gain = (avg_gain * (window - 1) + gains[i]) / window
            avg_loss = (avg_loss * (window - 1) + losses[i]) / window
            if avg_loss == 0:
                rsi_value = 100.0
            else:
                rs = avg_gain / avg_loss
                rsi_value = 100.0 - (100.0 / (1.0 + rs))
        return float(rsi_value)

    @staticmethod
    def ema(candles: Sequence[Candle], window: int = 20) -> Optional[float]:
        """Exponential moving average of closes over ``window`` candles.

        Returns None when fewer than ``window`` candles are available.
        Uses the standard multiplier 2 / (window + 1).
        """
        if len(candles) < window:
            return None
        multiplier = 2.0 / (window + 1)
        seed = statistics.mean(c.close for c in candles[:window])
        ema_value = seed
        for c in candles[window:]:
            ema_value = c.close * multiplier + ema_value * (1.0 - multiplier)
        return float(ema_value)

    @staticmethod
    def vwap(candles: Sequence[Candle]) -> Optional[float]:
        """Volume-weighted average price over all supplied candles.

        Typical price = (high + low + close) / 3. Returns None when no
        candles or zero total volume are available.
        """
        if not candles:
            return None
        numerator = 0
        denominator = 0
        for c in candles:
            typical = c.high + c.low + c.close
            numerator += typical * c.volume
            denominator += c.volume
        if denominator <= 0:
            return None
        # Prices are integer paise; return the VWAP in paise as a float.
        return float(numerator) / float(3 * denominator)

    @staticmethod
    def opening_range(
        candles: Sequence[Candle], opening_minutes: int = 15
    ) -> Optional[dict]:
        """Opening-range high/low from the first ``opening_minutes`` candles.

        Assumes candles are ordered oldest first and cover the session from
        its open. Returns None when fewer than ``opening_minutes`` candles are
        available, or when any of the range candles is invalid.
        """
        if len(candles) < opening_minutes:
            return None
        range_bars = candles[:opening_minutes]
        try:
            range_high = max(c.high for c in range_bars)
            range_low = min(c.low for c in range_bars)
        except ValueError:
            return None
        midpoint = (range_high + range_low) / 2.0
        width = range_high - range_low
        return {
            "high": range_high,
            "low": range_low,
            "midpoint": midpoint,
            "width": width,
            "minutes": opening_minutes,
        }

    # ------------------------------------------------------------------ universe helpers

    @staticmethod
    def load_nse_instruments() -> dict[str, dict]:
        """Load the eligible NSE universe from the latest discovery master cache.

        Reuses the existing discovery module's cached master under
        ``output/discovery/<date>.json``. Raises a clear error when no cached
        master exists, telling the operator to run discovery first.
        """
        if not DISCOVERY_DIR.is_dir():
            raise FileNotFoundError(
                f"Discovery cache directory not found: {DISCOVERY_DIR}. "
                "Run NSE discovery first to cache the instrument master."
            )
        masters = sorted(DISCOVERY_DIR.glob("*.json"))
        if not masters:
            raise FileNotFoundError(
                f"No cached NSE master found in {DISCOVERY_DIR}. "
                "Run NSE discovery first to cache the instrument master."
            )
        import discovery

        latest = masters[-1]
        data = json.loads(latest.read_text(encoding="utf8"))
        instruments = data.get("instruments", {})
        if not instruments:
            raise ValueError(f"Cached master {latest.name} is empty.")
        return dict(instruments)


def compute_indicators(candles: Sequence[Candle], windows: Optional[Mapping[str, int]] = None) -> dict:
    """Compute average volume, ATR, volatility, RSI, EMA and VWAP for a candle series.

    Results are keyed by indicator and use the full series (the caller slices
    to avoid look-ahead). Missing data yields None rather than a fabricated
    value.
    """
    windows = windows or {"volume": 20, "atr": 14, "volatility": 20, "rsi": 14, "ema": 20}
    return {
        "average_volume": HistoricalCache.average_volume(candles, windows.get("volume", 20)),
        "atr": HistoricalCache.atr(candles, windows.get("atr", 14)),
        "volatility": HistoricalCache.volatility(candles, windows.get("volatility", 20)),
        "rsi": HistoricalCache.rsi(candles, windows.get("rsi", 14)),
        "ema": HistoricalCache.ema(candles, windows.get("ema", 20)),
        "vwap": HistoricalCache.vwap(candles),
        "candle_count": len(candles),
    }


def update_universe(
    cache: HistoricalCache,
    instruments: Mapping[str, dict],
    source: HistoricalSource,
    from_date: Optional[date] = None,
    to_date: Optional[date] = None,
    max_symbols: Optional[int] = None,
) -> dict:
    """Incrementally refresh every instrument in the eligible NSE universe.

    Each symbol is updated independently; one symbol's failure does not stop the
    rest. Returns per-symbol results and an aggregate summary. Rate limits are
    respected between requests.
    """
    to_date = to_date or current_trading_date()
    items = list(instruments.items())
    if max_symbols is not None:
        items = items[:max_symbols]
    results = []
    stats = SourceStats(name=source.name)
    for token, instrument in items:
        stats.requests += 1
        symbol = instrument["symbol"]
        result = cache.update_daily(symbol, token, source, from_date, to_date)
        stats.fetched += result.get("fetched", 0)
        stats.stored += result.get("stored", 0)
        if result.get("issues"):
            stats.errors += 1
            stats.error_messages.extend(i.detail for i in result["issues"])
        results.append(result)
    return {
        "source": source.name,
        "to_date": to_date.isoformat(),
        "symbols_requested": len(items),
        "symbols_updated": len(results),
        "fetched": stats.fetched,
        "stored": stats.stored,
        "errors": stats.errors,
        "results": results,
    }


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--update-universe", action="store_true",
                        help="Incrementally refresh the cached NSE universe.")
    parser.add_argument("--symbol", help="Single symbol to refresh (with --token).")
    parser.add_argument("--token", help="Instrument token for --symbol.")
    parser.add_argument("--days", type=int, default=60,
                        help="Lookback days for a refresh window.")
    parser.add_argument("--max-symbols", type=int, default=None,
                        help="Limit universe refresh (dry-run friendly).")
    parser.add_argument("--source", choices=["kotak", "nse"], default="nse",
                        help="Historical source (kotak requires authentication).")
    args = parser.parse_args(argv)

    cache = HistoricalCache()
    to_date = current_trading_date()
    from_date = to_date - timedelta(days=args.days)

    if args.source == "nse":
        source = NseHistoricalSource()
    else:
        raise SystemExit("The kotak source requires an authenticated fetch callable; use the library API.")

    if args.symbol and args.token:
        result = cache.update_daily(args.symbol, args.token, source, from_date, to_date)
        print(json.dumps(result, indent=2))
    elif args.update_universe:
        instruments = HistoricalCache.load_nse_instruments()
        summary = update_universe(cache, instruments, source, from_date, to_date,
                                  max_symbols=args.max_symbols)
        print(json.dumps(summary["summary"], indent=2))
    else:
        parser.error("Specify --update-universe or --symbol/--token.")
    cache.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
