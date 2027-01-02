"""Persistent historical OHLCV market data cache for NSE cash instruments.

Read-only market data discovery and caching. No order placement. PAPER-only.
The cache never authenticates to a broker; historical sources are pluggable and
the operator chooses which source (Kotak after authentication, NSE best-effort,
or operator-supplied CSV) populates the cache.

Price-unit contract (single conversion point)
---------------------------------------------
* Historical sources return prices in **rupees** (raw, e.g. 2500.00) and volumes
  as whole shares.
* :func:`_normalize_candle` converts rupees to integer paise exactly once via
  :func:`night_trader.paise`. Sources must NOT pre-convert to paise; doing so
  distorts prices by 100x.
* The cache stores integer paise to match the rest of the codebase.

Intraday support
----------------
* Candles are keyed by ``trade_timestamp`` (UTC, timezone-aware) so the cache can
  hold minute-level bars. ``trade_date`` is derived for day-level coverage and
  grouping queries.
* Look-ahead bias is avoided: loads are bounded by the requested end timestamp
  / date, and indicators never read ahead.
* The NSE public endpoint typically returns a bot-challenge HTML page to
  scripted clients (observed during development), so the Nse source is
  best-effort and records failures instead of silently fabricating data.
"""

from __future__ import annotations

import json
import math
import sqlite3
from contextlib import closing
import statistics
import threading
import time as _time
from abc import ABC, abstractmethod
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Callable, Iterable, Mapping, Optional, Sequence

from backend.core.market_time import IST, timestamp
from backend.core.file_io import atomic_write
from backend.core.money import paise
from backend.core.paths import ROOT
from backend.core.market_time import NSE_CALENDAR, current_trading_date

DEFAULT_CACHE_PATH = ROOT / "output" / "market-data" / "historical_cache.sqlite3"
DISCOVERY_DIR = ROOT / "output" / "discovery"

SESSION_OPEN = dtime(9, 15)
SESSION_CLOSE = dtime(15, 30)

# Default conservative spacing between historical requests to the same source.
DEFAULT_MIN_INTERVAL_SECONDS = 1.0

# A symbol needs at least this many candles before trend/volatility indicators
# are reported; fewer candles still supports average volume and coverage.
MIN_CANDLES_FOR_INDICATORS = 5

# Holdout window: NSE sessions on/after this date are reserved for untouched
# evaluation and must not be used for strategy tuning or ranking decisions.
HOLDOUT_FROM = date(2026, 12, 4)

# Sanity bound: prices above this many rupees are likely paise mislabeled as
# rupees (a source contract violation) and are rejected at the boundary.
MAX_REASONABLE_PRICE_RUPEES = 1_00_000.0

# Price unit required at the ingestion boundary. Sources must declare whether
# prices are in rupees or paise; the cache converts rupees to paise exactly once.
PRICE_UNIT_RUPEES = "rupees"
PRICE_UNIT_PAISE = "paise"
VALID_PRICE_UNITS = {PRICE_UNIT_RUPEES, PRICE_UNIT_PAISE}


class CandleError(ValueError):
    """Raised when a historical candle fails validation."""


@dataclass(frozen=True)
class Candle:
    """One validated OHLCV bar, all prices in integer paise.

    ``trade_timestamp`` is the bar's UTC close time (timezone-aware). Bars may
    be daily (timestamp at 00:00 UTC of the trading date) or intraday (any
    minute-aligned timestamp). ``trade_date`` is derived from the timestamp.
    """

    symbol: str
    token: str
    trade_timestamp: datetime
    trade_date: date
    open: int
    high: int
    low: int
    close: int
    volume: int

    @property
    def typical_price(self) -> Decimal:
        return (Decimal(self.open + self.high + self.low + self.close) / Decimal(4)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )


@dataclass(frozen=True)
class CandleIssue:
    """A data-quality problem found during cache validation."""

    symbol: str
    token: str
    trade_timestamp: Optional[datetime]
    trade_date: Optional[date]
    kind: str  # missing | duplicate | invalid | future | off_interval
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
    """A source of historical OHLCV candles.

    Sources should declare every raw row's ``unit`` as ``"rupees"`` or
    ``"paise"``. The cache converts rupees to paise exactly once in
    :func:`_normalize_candle` and rejects rows without a valid unit.
    Volumes are whole shares.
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
        """Return daily raw candle dicts with keys date, open, high, low, close, volume, unit.

        ``date`` is an ISO-8601 calendar date; ``unit`` declares rupees or paise.
        """

    @abstractmethod
    def fetch_intraday(
        self, symbol: str, token: str, from_timestamp: datetime, to_timestamp: datetime
    ) -> list[dict]:
        """Return intraday raw candle dicts with keys timestamp, open, high, low, close, volume, unit.

        ``timestamp`` is an ISO-8601 UTC datetime; ``unit`` declares rupees or paise.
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
                self._retry_after = max(self._retry_after, _time.monotonic() + float(retry_after))


class KotakHistoricalSource(HistoricalSource):
    """Kotak Neo historical candles, used only with an authenticated session.

    The constructor takes fetch callables so the cache never imports or holds the
    Kotak SDK. Prices must be returned in rupees (the cache converts to paise
    once).
    """

    def __init__(
        self,
        fetch_daily: Callable[[str, str, date, date], list[dict]],
        fetch_intraday: Optional[
            Callable[[str, str, datetime, datetime], list[dict]]
        ] = None,
    ):
        self._fetch_daily = fetch_daily
        self._fetch_intraday = fetch_intraday
        self._daily_calls = 0
        self._intraday_calls = 0

    @property
    def name(self) -> str:
        return "kotak"

    @property
    def min_interval_seconds(self) -> float:
        return 1.0

    def fetch_daily(self, symbol: str, token: str, from_date: date, to_date: date) -> list[dict]:
        self._daily_calls += 1
        return self._fetch_daily(symbol, token, from_date, to_date)

    def fetch_intraday(
        self, symbol: str, token: str, from_timestamp: datetime, to_timestamp: datetime
    ) -> list[dict]:
        if self._fetch_intraday is None:
            raise CandleError("Kotak intraday fetch callable not configured.")
        self._intraday_calls += 1
        return self._fetch_intraday(symbol, token, from_timestamp, to_timestamp)

    @property
    def call_count(self) -> int:
        return self._daily_calls

    @property
    def intraday_call_count(self) -> int:
        return self._intraday_calls


class NseHistoricalSource(HistoricalSource):
    """NSE daily candles via httpx â€” **PROHIBITED for automated collection**.

    NSE's published circular (NSE/CMTR/71775 and website terms) prohibits
    scripted website downloads and scraping. An ``authorize_nse=True`` flag
    records an operator assertion but does not grant or verify data-source
    permission under NSE's terms.

    This class is retained for documentation and testing of the ingestion
    boundary only. For production use, obtain historical data from a source
    whose written terms permit the intended research and PAPER use (e.g.
    Kotak Neo after authentication, or an operator-supplied CSV).
    """

    BASE_URL = "https://www.nseindia.com/api/historical/cm/equity"

    def __init__(self, client=None, headers=None, authorize_nse=False):
        if not authorize_nse:
            raise CandleError(
                "NseHistoricalSource is disabled. NSE's published terms prohibit "
                "scripted website downloads and scraping. Use a source whose "
                "written terms permit the intended collection (e.g. Kotak Neo "
                "or operator-supplied CSV)."
            )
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
            # Prices are returned in rupees; declare the unit explicitly.
            candles.append(
                {
                    "date": at.isoformat(),
                    "open": row.get("CH_OPENING_PRICE"),
                    "high": row.get("CH_TRADE_HIGH_PRICE"),
                    "low": row.get("CH_TRADE_LOW_PRICE"),
                    "close": row.get("CH_CLOSING_PRICE"),
                    "volume": int(row.get("CH_TOTAL_TRADED_QUANTITY") or 0),
                    "unit": PRICE_UNIT_RUPEES,
                }
            )
        return candles

    def fetch_intraday(
        self, symbol: str, token: str, from_timestamp: datetime, to_timestamp: datetime
    ) -> list[dict]:
        raise CandleError("NseHistoricalSource does not support intraday candles.")


def _parse_date(value) -> date:
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value), "%Y-%m-%d").date()


def _parse_timestamp(value) -> datetime:
    """Parse an ISO-8601 timestamp to a timezone-aware UTC datetime."""
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _validate_price_rupees(value, field: str) -> Decimal:
    """Validate and return a price in rupees.

    Rejects values that look like paise mislabeled as rupees (which would inflate
    prices 100x downstream). Sources must return rupees.
    """
    try:
        price = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise CandleError(f"{field} is not a valid price: {value!r}") from exc
    if not price.is_finite() or price <= 0:
        raise CandleError(f"{field} must be a positive rupee price, got {value!r}")
    if price > MAX_REASONABLE_PRICE_RUPEES:
        raise CandleError(
            f"{field} {price} rupees exceeds {MAX_REASONABLE_PRICE_RUPEES:,.0f}; "
            "possible paise-mislabeled-as-rupees (source contract violation)."
        )
    return price


def _normalize_candle(symbol: str, token: str, row: dict) -> Candle:
    """Normalize one raw candle row into a :class:`Candle` (prices in paise).

    This is the **single** rupees->paise conversion point. ``row`` must supply
    prices and a ``unit`` field declaring whether they are in rupees or paise.
    Prices declared as rupees are converted to paise exactly once here; prices
    declared as paise are stored directly. A missing or unknown unit is rejected
    to prevent silent 100x price distortion.
    """
    raw_date = row.get("date")
    raw_ts = row.get("timestamp") or row.get("at")

    if raw_ts is not None:
        trade_timestamp = _parse_timestamp(raw_ts)
        trade_date = trade_timestamp.astimezone(IST).date()
    elif raw_date is not None:
        trade_date = _parse_date(raw_date)
        trade_timestamp = datetime.combine(
            trade_date, dtime(0, 0), tzinfo=timezone.utc
        )
    else:
        raise CandleError("candle row has no date or timestamp")

    unit = row.get("unit")
    if unit not in VALID_PRICE_UNITS:
        raise CandleError(
            f"candle row missing or invalid price unit (expected one of "
            f"{sorted(VALID_PRICE_UNITS)}, got {unit!r}); "
            "sources must declare whether prices are rupees or paise."
        )

    if unit == PRICE_UNIT_RUPEES:
        open_paise = paise(_validate_price_rupees(row.get("open"), "open"))
        high_paise = paise(_validate_price_rupees(row.get("high"), "high"))
        low_paise = paise(_validate_price_rupees(row.get("low"), "low"))
        close_paise = paise(_validate_price_rupees(row.get("close"), "close"))
    else:
        # Prices already in paise: validate range, then store directly.
        def _paise_value(value, field):
            price = Decimal(str(value))
            if not price.is_finite() or price <= 0:
                raise CandleError(f"{field} must be a positive paise price, got {value!r}")
            return int(price)

        open_paise = _paise_value(row.get("open"), "open")
        high_paise = _paise_value(row.get("high"), "high")
        low_paise = _paise_value(row.get("low"), "low")
        close_paise = _paise_value(row.get("close"), "close")

    return Candle(
        symbol=symbol,
        token=token,
        trade_timestamp=trade_timestamp,
        trade_date=trade_date,
        open=open_paise,
        high=high_paise,
        low=low_paise,
        close=close_paise,
        volume=int(row.get("volume", 0) or 0),
    )


def _valid_ohlc(candle: Candle) -> Optional[str]:
    """Return a rejection reason if the OHLC relationship is invalid, else None."""
    if candle.volume < 0:
        return "negative volume"
    if not (0 < candle.low <= min(candle.open, candle.close) <= max(candle.open, candle.close) <= candle.high):
        return "invalid OHLC relationship"
    return None


def _session_bounds(trade_date: date):
    """Return (session_open_ts, session_close_ts) UTC for an NSE trading date."""
    open_ts = datetime.combine(trade_date, SESSION_OPEN, IST).astimezone(timezone.utc)
    close_ts = datetime.combine(trade_date, SESSION_CLOSE, IST).astimezone(timezone.utc)
    return open_ts, close_ts


class HistoricalCache:
    """SQLite-backed persistent cache of OHLCV candles.

    Candles are keyed by (symbol, token, trade_timestamp) so both daily and
    intraday bars can be stored. ``trade_date`` is a derived column used for
    day-level coverage and grouping.
    """

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS cache_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS candles (
        symbol TEXT NOT NULL,
        token TEXT NOT NULL,
        trade_timestamp TEXT NOT NULL,
        trade_date TEXT NOT NULL,
        open INTEGER NOT NULL,
        high INTEGER NOT NULL,
        low INTEGER NOT NULL,
        close INTEGER NOT NULL,
        volume INTEGER NOT NULL,
        source TEXT NOT NULL,
        fetched_at TEXT NOT NULL,
        PRIMARY KEY (symbol, token, trade_timestamp)
    );
    CREATE INDEX IF NOT EXISTS idx_candles_symbol_date ON candles(symbol, token, trade_date);
    CREATE INDEX IF NOT EXISTS idx_candles_symbol_ts ON candles(symbol, token, trade_timestamp);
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
        from_timestamp TEXT NOT NULL,
        to_timestamp TEXT NOT NULL,
        requested INTEGER NOT NULL DEFAULT 0,
        fetched INTEGER NOT NULL DEFAULT 0,
        stored INTEGER NOT NULL DEFAULT 0,
        errors TEXT NOT NULL DEFAULT ''
    );
    CREATE TABLE IF NOT EXISTS daily_absences (
        symbol TEXT NOT NULL,
        token TEXT NOT NULL,
        trade_date TEXT NOT NULL,
        source TEXT NOT NULL,
        confirmed_at TEXT NOT NULL,
        PRIMARY KEY (symbol, token, trade_date, source)
    );
    CREATE INDEX IF NOT EXISTS idx_daily_absences_symbol_date
        ON daily_absences(symbol, token, trade_date);
    CREATE TABLE IF NOT EXISTS minute_absences (
        symbol TEXT NOT NULL,
        token TEXT NOT NULL,
        trade_timestamp TEXT NOT NULL,
        trade_date TEXT NOT NULL,
        source TEXT NOT NULL,
        confirmed_at TEXT NOT NULL,
        PRIMARY KEY (symbol, token, trade_timestamp, source)
    );
    CREATE INDEX IF NOT EXISTS idx_minute_absences_symbol_date
        ON minute_absences(symbol, token, trade_date);
    """

    def __init__(self, path: Optional[Path] = None, source: Optional[HistoricalSource] = None, *, read_only=False):
        self.read_only = read_only
        self.path = Path(path or DEFAULT_CACHE_PATH)
        if not read_only:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.source = source
        self.limiter = RateLimiter(source.min_interval_seconds if source else DEFAULT_MIN_INTERVAL_SECONDS)
        self._lock = threading.RLock()
        self._local = threading.local()
        if not read_only:
            self._init_db()

    def _init_db(self) -> None:
        # Inspect and migrate under the same transaction, before switching
        # journal mode or publishing a usable connection to other callers.
        with closing(sqlite3.connect(self.path, timeout=30)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("PRAGMA user_version").fetchone()[0] not in {0, 1, 2}:
                raise ValueError("Unsupported historical cache SQLite version.")
            tables = {row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )}
            version = None
            if "cache_meta" in tables:
                version = db.execute(
                    "SELECT value FROM cache_meta WHERE key='schema_version'"
                ).fetchone()
                if version is None or version[0] not in {"1", "2"}:
                    raise ValueError("Unsupported historical cache schema.")
            if tables and "candles" not in tables:
                raise ValueError("Historical cache database has no candle table.")
            legacy = False
            if "candles" in tables:
                info = list(db.execute("PRAGMA table_info(candles)"))
                columns = {row[1] for row in info}
                common = {"symbol", "token", "trade_date", "open", "high", "low",
                          "close", "volume", "source", "fetched_at"}
                legacy = "trade_timestamp" not in columns
                key = [row[1] for row in sorted(info, key=lambda row: row[5]) if row[5]]
                expected_key = ["symbol", "token", "trade_date" if legacy else "trade_timestamp"]
                if (columns != (common if legacy else common | {"trade_timestamp"})
                        or key != expected_key or (legacy and version and version[0] == "2")):
                    raise ValueError("Unsupported historical candle layout.")
                if legacy:
                    db.execute("ALTER TABLE candles RENAME TO legacy_daily_candles")
            for statement in self.SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if legacy:
                db.execute(
                    "INSERT INTO candles SELECT symbol, token, trade_date || 'T00:00:00+00:00', "
                    "trade_date, open, high, low, close, volume, source, fetched_at "
                    "FROM legacy_daily_candles"
                )
                db.execute("DROP TABLE legacy_daily_candles")
                db.execute("CREATE INDEX IF NOT EXISTS idx_candles_symbol_date "
                           "ON candles(symbol, token, trade_date)")
            db.execute(
                "INSERT INTO cache_meta VALUES ('schema_version', '2') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )

    def _connect(self) -> sqlite3.Connection:
        db = getattr(self._local, "db", None)
        if db is None:
            target = self.path.resolve().as_uri() + "?mode=ro" if self.read_only else self.path
            db = sqlite3.connect(target, timeout=30, uri=self.read_only)
            if not self.read_only:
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
        seen_ts: set[datetime] = set()
        with self._lock:
            with self._connect() as db:
                for row in rows:
                    try:
                        candle = _normalize_candle(symbol, token, row)
                    except (KeyError, TypeError, ValueError, InvalidOperation, CandleError) as exc:
                        ts = None
                        d = None
                        try:
                            if row.get("timestamp") or row.get("at"):
                                ts = _parse_timestamp(row.get("timestamp") or row.get("at"))
                            elif row.get("date"):
                                d = _parse_date(row.get("date"))
                        except Exception:
                            pass
                        issues.append(CandleIssue(symbol, token, ts, d, "invalid", str(exc)))
                        skipped += 1
                        continue
                    reason = _valid_ohlc(candle)
                    if reason:
                        issues.append(
                            CandleIssue(
                                symbol, token, candle.trade_timestamp, candle.trade_date,
                                "invalid", reason,
                            )
                        )
                        skipped += 1
                        continue
                    if candle.trade_timestamp in seen_ts:
                        issues.append(
                            CandleIssue(
                                symbol, token, candle.trade_timestamp, candle.trade_date,
                                "duplicate", f"Duplicate {candle.trade_timestamp.isoformat()}",
                            )
                        )
                        skipped += 1
                        continue
                    seen_ts.add(candle.trade_timestamp)
                    if candle.trade_timestamp > datetime.now(timezone.utc):
                        issues.append(
                            CandleIssue(
                                symbol, token, candle.trade_timestamp, candle.trade_date,
                                "future", "Future candle not stored",
                            )
                        )
                        skipped += 1
                        continue
                    db.execute(
                        """INSERT INTO candles(symbol, token, trade_timestamp, trade_date, open, high,
                           low, close, volume, source, fetched_at)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(symbol, token, trade_timestamp) DO UPDATE SET
                           open=excluded.open, high=excluded.high, low=excluded.low,
                           close=excluded.close, volume=excluded.volume,
                           source=excluded.source, fetched_at=excluded.fetched_at
                           WHERE excluded.fetched_at > candles.fetched_at""",
                        (
                            candle.symbol, candle.token, candle.trade_timestamp.isoformat(),
                            candle.trade_date.isoformat(), candle.open, candle.high,
                            candle.low, candle.close, candle.volume, source_name, now,
                        ),
                    )
                    stored += 1
                    if candle.trade_timestamp == datetime.combine(
                        candle.trade_date, dtime(0), tzinfo=timezone.utc
                    ):
                        db.execute(
                            """DELETE FROM daily_absences
                               WHERE symbol=? AND token=? AND trade_date=? AND source=?""",
                            (
                                candle.symbol, candle.token, candle.trade_date.isoformat(),
                                source_name,
                            ),
                        )
                    db.execute(
                        """DELETE FROM minute_absences
                           WHERE symbol=? AND token=? AND trade_timestamp=? AND source=?""",
                        (
                            candle.symbol, candle.token,
                            candle.trade_timestamp.isoformat(), source_name,
                        ),
                    )
                self._refresh_coverage(db, symbol, token)
                db.commit()
        return {"stored": stored, "skipped": skipped, "issues": issues}

    def record_daily_absences(
        self,
        symbol: str,
        token: str,
        dates: Sequence[date],
        source_name: str,
    ) -> int:
        """Persist trading dates a successful source response omitted.

        This records absence metadata only; it never creates a candle. Dates
        that already have a daily candle from the same source are ignored.
        """
        now = datetime.now(IST).isoformat()
        normalized = sorted({_parse_date(value) for value in dates})
        recorded = 0
        with self._lock:
            with self._connect() as db:
                for trade_date in normalized:
                    if not NSE_CALENDAR.is_historical_trading_day(trade_date):
                        continue
                    exists = db.execute(
                        """SELECT 1 FROM candles
                           WHERE symbol=? AND token=? AND trade_date=? AND source=?
                             AND trade_timestamp = trade_date || 'T00:00:00+00:00'
                           LIMIT 1""",
                        (symbol, token, trade_date.isoformat(), source_name),
                    ).fetchone()
                    if exists:
                        db.execute(
                            """DELETE FROM daily_absences
                               WHERE symbol=? AND token=? AND trade_date=? AND source=?""",
                            (symbol, token, trade_date.isoformat(), source_name),
                        )
                        continue
                    db.execute(
                        """INSERT INTO daily_absences
                               (symbol, token, trade_date, source, confirmed_at)
                           VALUES(?,?,?,?,?)
                           ON CONFLICT(symbol, token, trade_date, source) DO UPDATE SET
                           confirmed_at=excluded.confirmed_at""",
                        (symbol, token, trade_date.isoformat(), source_name, now),
                    )
                    recorded += 1
                db.commit()
        return recorded

    def confirmed_daily_absences(
        self,
        symbol: str,
        token: str,
        source_name: str,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> list[date]:
        """Return persisted broker-confirmed absent trading dates, oldest first."""
        clauses = ["symbol=?", "token=?", "source=?"]
        params: list = [symbol, token, source_name]
        if from_date is not None:
            clauses.append("trade_date >= ?")
            params.append(_parse_date(from_date).isoformat())
        if to_date is not None:
            clauses.append("trade_date <= ?")
            params.append(_parse_date(to_date).isoformat())
        where = " AND ".join(clauses)
        with self._lock:
            with self._connect() as db:
                rows = db.execute(
                    f"""SELECT trade_date FROM daily_absences
                        WHERE {where} ORDER BY trade_date""",
                    params,
                ).fetchall()
        return [_parse_date(row[0]) for row in rows]

    def record_minute_absences(
        self,
        symbol: str,
        token: str,
        timestamps: Sequence[datetime],
        source_name: str,
    ) -> int:
        """Persist regular-session minute timestamps a successful response omitted.

        Only minute-aligned instants during an NSE regular session on a trading
        day are eligible. This records metadata only; it never creates a candle.
        Timestamps that already have a stored candle from the same source are
        skipped (and any matching absence is removed).
        """
        now = datetime.now(IST).isoformat()
        eligible = set()
        for value in timestamps:
            at = _parse_timestamp(value)
            local = at.astimezone(IST)
            if at.second or at.microsecond:
                continue
            if not NSE_CALENDAR.is_historical_trading_day(local.date()):
                continue
            if not (SESSION_OPEN <= local.time() < SESSION_CLOSE):
                continue
            eligible.add(at)
        recorded = 0
        with self._lock:
            with self._connect() as db:
                for at in sorted(eligible):
                    trade_date = at.astimezone(IST).date().isoformat()
                    stamp = at.isoformat()
                    exists = db.execute(
                        """SELECT 1 FROM candles
                           WHERE symbol=? AND token=? AND trade_timestamp=? AND source=?
                           LIMIT 1""",
                        (symbol, token, stamp, source_name),
                    ).fetchone()
                    if exists:
                        db.execute(
                            """DELETE FROM minute_absences
                               WHERE symbol=? AND token=? AND trade_timestamp=? AND source=?""",
                            (symbol, token, stamp, source_name),
                        )
                        continue
                    db.execute(
                        """INSERT INTO minute_absences
                               (symbol, token, trade_timestamp, trade_date, source, confirmed_at)
                           VALUES(?,?,?,?,?,?)
                           ON CONFLICT(symbol, token, trade_timestamp, source)
                           DO UPDATE SET confirmed_at=excluded.confirmed_at""",
                        (symbol, token, stamp, trade_date, source_name, now),
                    )
                    recorded += 1
                db.commit()
        return recorded

    def purge_minute_absences(self, source_name: str) -> int:
        """Delete all minute absence records for a source.

        Returns the number of records deleted. Used to invalidate stale
        absences that were cached under an older heuristic before the
        reconciliation policy was enforced.
        """
        with self._lock:
            with self._connect() as db:
                cursor = db.execute("DELETE FROM minute_absences WHERE source=?", (source_name,))
                db.commit()
                return cursor.rowcount

    def confirmed_minute_absences(
        self,
        symbol: str,
        token: str,
        source_name: str,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> list[datetime]:
        """Return persisted no-trade minute timestamps (UTC), oldest first."""
        clauses = ["symbol=?", "token=?", "source=?"]
        params: list = [symbol, token, source_name]
        if from_date is not None:
            clauses.append("trade_date >= ?")
            params.append(_parse_date(from_date).isoformat())
        if to_date is not None:
            clauses.append("trade_date <= ?")
            params.append(_parse_date(to_date).isoformat())
        where = " AND ".join(clauses)
        with self._lock:
            with self._connect() as db:
                rows = db.execute(
                    f"""SELECT trade_timestamp FROM minute_absences
                        WHERE {where} ORDER BY trade_timestamp""",
                    params,
                ).fetchall()
        return [_parse_timestamp(row[0]) for row in rows]

    # ------------------------------------------------------------------ load

    def load_candles(
        self,
        symbol: str,
        token: str,
        from_timestamp: Optional[datetime] = None,
        to_timestamp: Optional[datetime] = None,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
        source: Optional[str] = None,
        daily_only: bool = False,
    ) -> list[Candle]:
        """Return validated candles within bounds, oldest first.

        Bounds may be given as datestamps (inclusive day range) or timestamps
        (inclusive instant range). Never returns candles after the requested
        end, so downstream indicators cannot read ahead.
        """
        clauses = ["symbol=?", "token=?"]
        params: list = [symbol, token]
        if source is not None:
            clauses.append("source=?")
            params.append(source)
        if daily_only:
            clauses.append("trade_timestamp = trade_date || 'T00:00:00+00:00'")
        if from_timestamp is not None:
            if isinstance(from_timestamp, str):
                from_timestamp = _parse_timestamp(from_timestamp)
            clauses.append("trade_timestamp >= ?")
            params.append(from_timestamp.astimezone(timezone.utc).isoformat())
        if to_timestamp is not None:
            if isinstance(to_timestamp, str):
                to_timestamp = _parse_timestamp(to_timestamp)
            clauses.append("trade_timestamp <= ?")
            params.append(to_timestamp.astimezone(timezone.utc).isoformat())
        if from_date is not None:
            clauses.append("trade_date >= ?")
            params.append(from_date.isoformat())
        if to_date is not None:
            clauses.append("trade_date <= ?")
            params.append(to_date.isoformat())
        where = " AND ".join(clauses)
        with self._lock:
            with self._connect() as db:
                rows = db.execute(
                    f"""SELECT symbol, token, trade_timestamp, trade_date, open, high, low,
                               close, volume
                          FROM candles
                         WHERE {where}
                         ORDER BY trade_timestamp""",
                    params,
                ).fetchall()
        return [
            Candle(
                row[0], row[1], _parse_timestamp(row[2]), _parse_date(row[3]),
                row[4], row[5], row[6], row[7], row[8],
            )
            for row in rows
        ]

    def load_candles_daily(
        self, symbol: str, token: str, from_date: date, to_date: date
    ) -> list[Candle]:
        """Load daily bars, excluding timestamped intraday observations."""
        return self.load_candles(symbol, token, from_date=from_date, to_date=to_date,
                                 daily_only=True)

    def has_candle(self, symbol: str, token: str, trade_timestamp: datetime) -> bool:
        with self._lock:
            with self._connect() as db:
                row = db.execute(
                    "SELECT 1 FROM candles WHERE symbol=? AND token=? AND trade_timestamp=? LIMIT 1",
                    (symbol, token, trade_timestamp.astimezone(timezone.utc).isoformat()),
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
        """Trading days in [from_date, to_date] that have no cached candle."""
        cached = {c.trade_date for c in self.load_candles_daily(symbol, token, from_date, to_date)}
        missing = []
        current = from_date
        while current <= to_date:
            if NSE_CALENDAR.is_historical_trading_day(current) and current not in cached:
                missing.append(current)
            current += timedelta(days=1)
        return missing

    def missing_intraday_timestamps(
        self,
        symbol: str,
        token: str,
        trade_date: date,
        interval_minutes: int = 1,
    ) -> list[datetime]:
        """Intraday minute timestamps in session hours that are not cached."""
        if not NSE_CALENDAR.is_historical_trading_day(trade_date):
            return []
        open_ts, close_ts = _session_bounds(trade_date)
        cached = {
            c.trade_timestamp
            for c in self.load_candles(
                symbol, token, from_timestamp=open_ts, to_timestamp=close_ts
            )
        }
        missing = []
        current = open_ts
        while current < close_ts:
            if current not in cached:
                missing.append(current)
            current += timedelta(minutes=interval_minutes)
        return missing

    def _log_update(self, db, started_at, source_name, symbol, token, from_ts, to_ts,
                    requested, fetched, stored, errors):
        db.execute(
            """INSERT INTO update_log(started_at, source, symbol, token, from_timestamp,
                                     to_timestamp, requested, fetched, stored, errors)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                started_at, source_name, symbol, token,
                from_ts.astimezone(timezone.utc).isoformat(),
                to_ts.astimezone(timezone.utc).isoformat(),
                requested, fetched, stored, errors,
            ),
        )

    def update_daily(
        self,
        symbol: str,
        token: str,
        source: Optional[HistoricalSource] = None,
        from_date: Optional[date] = None,
        to_date: Optional[date] = None,
    ) -> dict:
        """Incrementally refresh daily candles for one symbol up to ``to_date``.

        Only missing trading dates are fetched and stored; already-cached dates
        are skipped so a daily refresh is idempotent.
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
                                     datetime.combine(min(missing), dtime(0), timezone.utc),
                                     datetime.combine(max(missing), dtime(0), timezone.utc),
                                     len(missing), 0, 0, repr(exc))
                    db.commit()
            return {"symbol": symbol, "token": token, "source": source.name,
                    "requested": len(missing), "fetched": 0, "stored": 0,
                    "skipped": 0, "up_to_date": False,
                    "issues": [CandleIssue(symbol, token, None, to_date, "invalid",
                                           f"Source error: {exc}")]}
        missing_set = set(missing)
        rows = [r for r in raw if _parse_date(r.get("date")) in missing_set]
        result = self.store_candles(symbol, token, rows, source.name)
        fetched = len(raw)
        with self._lock:
            with self._connect() as db:
                self._log_update(db, started_at, source.name, symbol, token,
                                 datetime.combine(min(missing), dtime(0), timezone.utc),
                                 datetime.combine(max(missing), dtime(0), timezone.utc),
                                 len(missing), fetched, result["stored"], "")
                self._refresh_coverage(db, symbol, token)
                db.commit()
        return {"symbol": symbol, "token": token, "source": source.name,
                "requested": len(missing), "fetched": fetched, **result,
                "up_to_date": False}

    def update_intraday(
        self,
        symbol: str,
        token: str,
        source: Optional[HistoricalSource] = None,
        trade_date: Optional[date] = None,
        interval_minutes: int = 1,
    ) -> dict:
        """Incrementally refresh intraday minute candles for one session.

        Only missing session-minute timestamps are fetched.
        """
        source = source or self.source
        if source is None:
            raise ValueError("No historical source configured.")
        trade_date = trade_date or current_trading_date()
        open_ts, close_ts = _session_bounds(trade_date)
        missing = self.missing_intraday_timestamps(symbol, token, trade_date, interval_minutes)
        if not missing:
            return {"symbol": symbol, "token": token, "source": source.name,
                    "trade_date": trade_date.isoformat(), "requested": 0, "fetched": 0,
                    "stored": 0, "skipped": 0, "issues": [], "up_to_date": True}
        started_at = datetime.now(IST).isoformat()
        limiter = RateLimiter(source.min_interval_seconds)
        limiter.wait()
        try:
            raw = source.fetch_intraday(symbol, token, min(missing), max(missing))
            limiter.note_retry_after(None)
        except Exception as exc:
            limiter.note_retry_after(getattr(exc, "retry_after", None))
            with self._lock:
                with self._connect() as db:
                    self._log_update(db, started_at, source.name, symbol, token, min(missing),
                                     max(missing), len(missing), 0, 0, repr(exc))
                    db.commit()
            return {"symbol": symbol, "token": token, "source": source.name,
                    "trade_date": trade_date.isoformat(), "requested": len(missing),
                    "fetched": 0, "stored": 0, "skipped": 0, "up_to_date": False,
                    "issues": [CandleIssue(symbol, token, None, trade_date, "invalid",
                                           f"Source error: {exc}")]}
        missing_set = set(missing)
        rows = [r for r in raw if _parse_timestamp(r.get("timestamp") or r.get("at")) in missing_set]
        result = self.store_candles(symbol, token, rows, source.name)
        fetched = len(raw)
        with self._lock:
            with self._connect() as db:
                self._log_update(db, started_at, source.name, symbol, token, min(missing),
                                 max(missing), len(missing), fetched, result["stored"], "")
                db.commit()
        return {"symbol": symbol, "token": token, "source": source.name,
                "trade_date": trade_date.isoformat(), "requested": len(missing),
                "fetched": fetched, **result, "up_to_date": False}

    def _earliest_uncached(self, symbol: str, token: str, to_date: date) -> date:
        """The first trading day with no cached candle, scanning back from to_date."""
        current = to_date
        while current >= date(2020, 1, 1):
            if NSE_CALENDAR.is_historical_trading_day(current) and not self.has_candle_daily(symbol, token, current):
                return current
            current -= timedelta(days=1)
        return to_date

    def has_candle_daily(self, symbol: str, token: str, trade_date: date) -> bool:
        with self._lock:
            with self._connect() as db:
                row = db.execute(
                    "SELECT 1 FROM candles WHERE symbol=? AND token=? AND trade_date=? LIMIT 1",
                    (symbol, token, trade_date.isoformat()),
                ).fetchone()
        return row is not None

    # ------------------------------------------------------------------ coverage

    def _refresh_coverage(self, db, symbol: str, token: str) -> None:
        rows = db.execute(
            """SELECT MIN(trade_date), MAX(trade_date), COUNT(DISTINCT trade_date)
               FROM candles WHERE symbol=? AND token=?""",
            (symbol, token),
        ).fetchone()
        first_date, last_date, trading_days = rows
        expected = 0
        if first_date and last_date:
            d = _parse_date(first_date)
            end = _parse_date(last_date)
            while d <= end:
                if NSE_CALENDAR.is_historical_trading_day(d):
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

    def coverage_in_window(
        self, symbol: str, token: str, from_date: date, to_date: date
    ) -> dict:
        """Coverage within a requested window [from_date, to_date].

        Returns fetched and expected trading-day counts plus completeness for the
        window, so the ranker can gate on point-in-time data quality.
        """
        cov = self.coverage(symbol, token)
        candles = self.load_candles_daily(symbol, token, from_date, to_date)
        fetched_window = len(candles)
        expected_window = 0
        d = from_date
        while d <= to_date:
            if NSE_CALENDAR.is_historical_trading_day(d):
                expected_window += 1
            d += timedelta(days=1)
        completeness_window = (fetched_window / expected_window) if expected_window else 0.0
        return {
            "symbol": symbol, "token": token,
            "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
            "fetched_window": fetched_window, "expected_window": expected_window,
            "completeness_window": round(completeness_window, 4),
            "overall_completeness": cov.get("completeness"),
        }

    # ------------------------------------------------------------------ dataset versioning

    def data_version(self) -> str:
        """Return the persisted dataset version, or 'unset' if none is recorded."""
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM cache_meta WHERE key='data_version'"
            ).fetchone()
        return row[0] if row else "unset"

    def set_data_version(self, version: str, *, note: Optional[str] = None) -> None:
        """Persist a dataset version identifier.

        The version is an operator-assigned label for the collected historical
        dataset (for example a source, date range and collection run id). It is
        not validated by this module; callers should use it to record provenance
        and to distinguish one collected dataset from another.
        """
        value = str(version)
        with self._connect() as db:
            db.execute(
                "INSERT INTO cache_meta(key, value) VALUES('data_version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (value,),
            )
            if note is not None:
                db.execute(
                    "INSERT INTO cache_meta(key, value) VALUES('data_version_note', ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (str(note),),
                )
            db.commit()

    def schema_version(self) -> str:
        """Return the persisted cache schema version."""
        with self._connect() as db:
            row = db.execute(
                "SELECT value FROM cache_meta WHERE key='schema_version'"
            ).fetchone()
        return row[0] if row else "unset"

    def universe_coverage(self, instruments: Mapping[str, dict], from_date: date, to_date: date) -> dict:
        """Coverage report for every instrument in the eligible NSE universe."""
        report = {}
        total_trading = total_expected = 0
        complete = partial = empty = 0
        for token, instrument in instruments.items():
            symbol = instrument["symbol"]
            cov = self.coverage_in_window(symbol, token, from_date, to_date)
            status = ("complete" if cov["completeness_window"] >= 1.0
                      else ("partial" if cov["fetched_window"] else "empty"))
            if status == "complete":
                complete += 1
            elif status == "partial":
                partial += 1
            else:
                empty += 1
            total_trading += cov["fetched_window"]
            total_expected += cov["expected_window"]
            report[token] = {
                "symbol": symbol, "token": token, "name": instrument.get("name"),
                "status": status, **cov,
            }
        return {
            "instruments": report,
            "summary": {
                "total": len(instruments), "complete": complete, "partial": partial,
                "empty": empty,
                "total_fetched_window": total_trading,
                "total_expected_window": total_expected,
                "overall_completeness": round(total_trading / total_expected, 4)
                if total_expected else 0.0,
                "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
            },
        }

    @staticmethod
    def load_nse_instruments(master_path: Optional[Path] = None, *, as_of: Optional[date] = None) -> Mapping[str, dict]:
        """Load the NSE instrument universe from the most recent cached master.

        Returns a mapping of token -> instrument dict with keys: symbol, token,
        tick, isin, name. Uses the most recent cached master file from
        output/discovery/ if no explicit path is provided.

        With as_of, require an ISO-dated snapshot on or before that date.
        """
        import json
        import re

        if master_path is None:
            # Find the most recent master file in output/discovery/
            discovery_dir = ROOT / "output" / "discovery"
            if not discovery_dir.exists():
                raise FileNotFoundError(
                    "No cached NSE master available. Run discovery first to fetch the master."
                )
            master_files = sorted(discovery_dir.glob("*.json"), reverse=True)
            if as_of is not None:
                master_files = [path for path in master_files
                                if re.fullmatch(r"\d{4}-\d{2}-\d{2}", path.stem)
                                and path.stem <= as_of.isoformat()]
            if not master_files:
                raise FileNotFoundError(
                    "No cached NSE master available. Run discovery first to fetch the master."
                )
            master_path = master_files[0]

        data = json.loads(master_path.read_text(encoding="utf8"))
        instruments = data.get("instruments", {})
        if not instruments:
            raise ValueError(f"Cached master {master_path} contains no instruments.")
        return instruments

    # ------------------------------------------------------------------ validation

    def validate_range(self, symbol: str, token: str, from_date: date, to_date: date) -> list[CandleIssue]:
        """Find missing and invalid daily candles for one symbol in a range.

        Read-only and never mutates the cache.
        """
        issues: list[CandleIssue] = []
        cached = {c.trade_date: c for c in self.load_candles_daily(symbol, token, from_date, to_date)}
        current = from_date
        while current <= to_date:
            if NSE_CALENDAR.is_historical_trading_day(current):
                if current not in cached:
                    issues.append(CandleIssue(symbol, token, None, current, "missing",
                                              "No cached candle"))
                else:
                    candle = cached[current]
                    reason = _valid_ohlc(candle)
                    if reason:
                        issues.append(CandleIssue(symbol, token, candle.trade_timestamp,
                                                  current, "invalid", reason))
            current += timedelta(days=1)
        return issues

    # ------------------------------------------------------------------ indicators

    @staticmethod
    def average_volume(candles: Sequence[Candle], window: int = 20) -> Optional[float]:
        if len(candles) < window:
            return None
        return statistics.mean(c.volume for c in candles[-window:])

    @staticmethod
    def atr(candles: Sequence[Candle], window: int = 14) -> Optional[float]:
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
        atr_value = statistics.mean(trs[:window])
        for tr in trs[window:]:
            atr_value = (atr_value * (window - 1) + tr) / window
        return float(atr_value)

    @staticmethod
    def volatility(candles: Sequence[Candle], window: int = 20) -> Optional[float]:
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
        if average_volume is None or average_volume <= 0:
            return None
        return float(volume) / float(average_volume)

    @staticmethod
    def rsi(candles: Sequence[Candle], window: int = 14) -> Optional[float]:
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
        """VWAP over the supplied candles (session-reset by the caller).

        Typical price = (high + low + close) / 3.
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
        return float(numerator) / float(3 * denominator)

    @staticmethod
    def session_vwap(
        candles: Sequence[Candle], trade_date: date
    ) -> Optional[float]:
        """VWAP for one trading session (resets at the session boundary)."""
        session = [c for c in candles if c.trade_date == trade_date]
        return HistoricalCache.vwap(session)

    @staticmethod
    def opening_range(
        candles: Sequence[Candle], opening_minutes: int = 15,
        trade_date: Optional[date] = None,
    ) -> Optional[dict]:
        """Opening-range high/low from the regular opening time window.

        The range uses candles for one session (``trade_date`` when supplied,
        otherwise the last candle's date) whose India-time timestamps fall in
        ``[09:15, 09:15 + opening_minutes)``. It does not assume the first N
        returned bars belong to the opening window, which matters for sparse
        trade-minute data or multi-session histories.

        Returns None when no candle in the session falls inside the window.
        """
        if not candles:
            return None
        session_date = trade_date or candles[-1].trade_date
        opening_start = datetime.combine(session_date, SESSION_OPEN)
        opening_end = opening_start + timedelta(minutes=opening_minutes)
        start_time = opening_start.time()
        end_time = opening_end.time() if opening_end.date() == session_date else None
        range_bars = []
        for candle in candles:
            if candle.trade_date != session_date:
                continue
            local_time = candle.trade_timestamp.astimezone(IST).time()
            if local_time < start_time:
                continue
            if end_time is not None and local_time >= end_time:
                continue
            range_bars.append(candle)
        if not range_bars:
            return None
        range_high = max(c.high for c in range_bars)
        range_low = min(c.low for c in range_bars)
        midpoint = (range_high + range_low) / 2.0
        width = range_high - range_low
        return {
            "high": range_high,
            "low": range_low,
            "midpoint": midpoint,
            "width": width,
            "minutes": opening_minutes,
            "bars": len(range_bars),
        }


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
    """Incrementally refresh daily candles for every instrument in the universe."""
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
                        help="Incrementally refresh the cached NSE universe (daily).")
    parser.add_argument("--symbol", help="Single symbol to refresh (with --token).")
    parser.add_argument("--token", help="Instrument token for --symbol.")
    parser.add_argument("--days", type=int, default=60,
                        help="Lookback days for a refresh window.")
    parser.add_argument("--max-symbols", type=int, default=None,
                        help="Limit universe refresh (dry-run friendly).")
    parser.add_argument("--source", choices=["kotak"], default="kotak",
                        help="Historical source. Currently only kotak (requires "
                             "authentication) is supported. NSE automated collection "
                             "is prohibited by NSE's published terms.")
    args = parser.parse_args(argv)

    cache = HistoricalCache()
    to_date = current_trading_date()
    from_date = to_date - timedelta(days=args.days)

    raise SystemExit("The kotak source requires authenticated fetch callables; use the library API.")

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
