"""Isolated research SQLite database for offline historical dataset imports.

The database uses the existing :class:`~backend.market_data.cache.HistoricalCache`
schema for the ``candles`` table so the unchanged backtesting engine can read it
with ``HistoricalCache(path)``. It adds an explicit ownership marker and dataset
provenance/quality/revision tables. Production databases and existing SQLite
files that were not created by this module are rejected.
"""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from backend.core.market_time import IST
from backend.core.paths import ROOT
from backend.market_data.cache import HOLDOUT_FROM, HistoricalCache
from backend.market_data.datasets.models import UnsafeDatabaseError

OWNER_MARKER = "india_night_trader_offline_research_dataset"
DATASET_SCHEMA_VERSION = "1"

# Known production/trading databases that must never be opened for writes.
PROTECTED_DATABASE_PATHS: tuple[Path, ...] = (
    ROOT / "output" / "market-data" / "historical_cache.sqlite3",
    ROOT / "output" / "research" / "research.sqlite3",
    ROOT / "output" / "news" / "news.sqlite3",
    ROOT / "output" / "live-test" / "journal.sqlite3",
)

DATASET_SCHEMA = """
CREATE TABLE IF NOT EXISTS dataset_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dataset_imports (
    import_id TEXT PRIMARY KEY,
    provider_id TEXT NOT NULL,
    dataset_id TEXT NOT NULL,
    source_label TEXT NOT NULL,
    adjustment_basis TEXT NOT NULL,
    descriptor_json TEXT NOT NULL,
    filters_json TEXT NOT NULL,
    authorization_note TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    summary_json TEXT NOT NULL DEFAULT '{}',
    corporate_actions_json TEXT
);
CREATE TABLE IF NOT EXISTS dataset_files (
    import_id TEXT NOT NULL,
    file_key TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    error TEXT NOT NULL DEFAULT '',
    rows_read INTEGER NOT NULL DEFAULT 0,
    quality_json TEXT,
    PRIMARY KEY (import_id, file_key)
);
CREATE TABLE IF NOT EXISTS dataset_instruments (
    symbol TEXT NOT NULL,
    token TEXT NOT NULL,
    source_symbol TEXT NOT NULL,
    instrument_type TEXT NOT NULL,
    name TEXT,
    isin TEXT,
    series TEXT,
    provider_id TEXT NOT NULL,
    source_label TEXT NOT NULL,
    adjustment_basis TEXT NOT NULL,
    import_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (symbol, token, source_symbol)
);
CREATE TABLE IF NOT EXISTS dataset_symbol_provenance (
    symbol TEXT NOT NULL,
    token TEXT NOT NULL,
    provider_id TEXT NOT NULL,
    dataset_id TEXT NOT NULL,
    source_label TEXT NOT NULL,
    adjustment_basis TEXT NOT NULL,
    import_id TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (symbol, token)
);
CREATE TABLE IF NOT EXISTS dataset_candle_origin (
    symbol TEXT NOT NULL,
    token TEXT NOT NULL,
    trade_timestamp TEXT NOT NULL,
    import_id TEXT NOT NULL,
    file_key TEXT NOT NULL,
    PRIMARY KEY (symbol, token, trade_timestamp)
);
CREATE TABLE IF NOT EXISTS dataset_revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    import_id TEXT NOT NULL,
    file_key TEXT NOT NULL,
    symbol TEXT NOT NULL,
    token TEXT NOT NULL,
    trade_timestamp TEXT NOT NULL,
    existing_json TEXT NOT NULL,
    incoming_json TEXT NOT NULL,
    action TEXT NOT NULL,
    logged_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dataset_revisions_symbol
    ON dataset_revisions(symbol, token, trade_timestamp);
CREATE TABLE IF NOT EXISTS dataset_corporate_actions (
    import_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    ex_date TEXT NOT NULL,
    action_type TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    source_file TEXT NOT NULL,
    PRIMARY KEY (import_id, symbol, ex_date, action_type, source_file)
);
CREATE TABLE IF NOT EXISTS dataset_symbol_reports (
    import_id TEXT NOT NULL,
    symbol TEXT NOT NULL,
    report_json TEXT NOT NULL,
    generated_at TEXT NOT NULL,
    PRIMARY KEY (import_id, symbol)
);
CREATE TABLE IF NOT EXISTS dataset_unmapped_symbols (
    import_id TEXT NOT NULL,
    source_symbol TEXT NOT NULL,
    rows INTEGER NOT NULL DEFAULT 0,
    last_file TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (import_id, source_symbol)
);
"""


def utc_now_iso() -> str:
    return datetime.now(IST).isoformat()


class ResearchDatabase:
    """Owned, isolated research SQLite database connection."""

    def __init__(self, path: Path | str, *, create: bool = True):
        self.path = Path(path)
        resolved = self.path.resolve()
        for protected in PROTECTED_DATABASE_PATHS:
            if resolved == protected.resolve():
                raise UnsafeDatabaseError(
                    f"Refusing to open protected production database {self.path}"
                )
        if self.path.exists() and self.path.is_dir():
            raise UnsafeDatabaseError(f"Research database path is a directory: {self.path}")
        if not self.path.exists() and not create:
            raise FileNotFoundError(self.path)
        if self.path.exists() and self.path.stat().st_size > 0:
            self._verify_owned_marker()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.execute("PRAGMA foreign_keys=ON")
            self._initialize()
        except Exception:
            self.conn.close()
            raise

    def _verify_owned_marker(self) -> None:
        try:
            with closing(sqlite3.connect(self.path, timeout=30)) as check:
                table = check.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='dataset_meta'"
                ).fetchone()
                if not table:
                    raise UnsafeDatabaseError(
                        f"Refusing to write to existing non-research SQLite database {self.path}"
                    )
                row = check.execute(
                    "SELECT value FROM dataset_meta WHERE key='owner'"
                ).fetchone()
                version = check.execute(
                    "SELECT value FROM dataset_meta WHERE key='schema_version'"
                ).fetchone()
                if not row or row[0] != OWNER_MARKER:
                    raise UnsafeDatabaseError(
                        f"Refusing to write to SQLite database with unknown owner: {self.path}"
                    )
                if not version or version[0] != DATASET_SCHEMA_VERSION:
                    raise UnsafeDatabaseError(
                        f"Unsupported research dataset schema version in {self.path}"
                    )
        except UnsafeDatabaseError:
            raise
        except sqlite3.DatabaseError as exc:
            raise UnsafeDatabaseError(
                f"Refusing to open non-SQLite or corrupt file as research database: {exc}"
            ) from exc

    def _initialize(self) -> None:
        now = utc_now_iso()
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            # Create the shared cache tables so Existing HistoricalCache readers
            # and the unchanged backtester can open this isolated file.
            for statement in HistoricalCache.SCHEMA.split(";"):
                if statement.strip():
                    self.conn.execute(statement)
            self.conn.execute(
                "INSERT INTO cache_meta(key, value) VALUES('schema_version', '2') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )
            for statement in DATASET_SCHEMA.split(";"):
                if statement.strip():
                    self.conn.execute(statement)
            for key, value in (
                ("owner", OWNER_MARKER),
                ("schema_version", DATASET_SCHEMA_VERSION),
                ("created_at", now),
                ("holdout_from", HOLDOUT_FROM.isoformat()),
            ):
                self.conn.execute(
                    "INSERT OR IGNORE INTO dataset_meta(key, value) VALUES(?, ?)",
                    (key, value),
                )
            self.conn.execute("COMMIT")
        except Exception:
            self.conn.execute("ROLLBACK")
            raise

    # -------------------------------------------------------------- sql helpers
    def begin(self) -> None:
        self.conn.execute("BEGIN IMMEDIATE")

    def commit(self) -> None:
        self.conn.execute("COMMIT")

    def rollback(self) -> None:
        try:
            self.conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass

    def execute(self, sql: str, params: tuple = ()):
        return self.conn.execute(sql, params)

    def query_one(self, sql: str, params: tuple = ()) -> Optional[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchone()

    def query_all(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def close(self) -> None:
        try:
            self.conn.close()
        finally:
            pass

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.rollback()
        self.close()

    # -------------------------------------------------------------- helpers
    def get_import(self, import_id: str) -> Optional[dict[str, Any]]:
        row = self.query_one(
            "SELECT * FROM dataset_imports WHERE import_id=?", (import_id,)
        )
        return _row_dict(row) if row else None

    def list_imports(self) -> list[dict[str, Any]]:
        rows = self.query_all(
            "SELECT import_id, provider_id, dataset_id, source_label, adjustment_basis, "
            "status, started_at, completed_at, filters_json FROM dataset_imports "
            "ORDER BY started_at DESC, import_id DESC"
        )
        return [_row_dict(row) for row in rows]


def _row_dict(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    for key in ("descriptor_json", "filters_json", "summary_json", "corporate_actions_json",
                "quality_json", "report_json", "existing_json", "incoming_json",
                "payload_json"):
        if key in result and isinstance(result[key], str):
            try:
                result[key] = json.loads(result[key]) if result[key] else None
            except json.JSONDecodeError:
                pass
    return result
