"""Local-file-only adapters for offline historical dataset snapshots.

No adapter downloads a dataset or contacts a broker/exchange. Parquet files are
read through DuckDB with projection and predicate filtering; compressed CSV
files are streamed line by line. Each adapter yields bounded streams of
:class:`~backend.market_data.datasets.models.RawBar` records and declares its
schema, units, timestamp convention and adjustment basis explicitly.
"""

from __future__ import annotations

import csv
import gzip
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Iterator, Optional

from backend.core.market_time import IST
from backend.market_data.datasets.catalog import DATASET_CATALOG
from backend.market_data.datasets.models import (
    DatasetDescriptor,
    DatasetError,
    DatasetFilters,
    DatasetFormatError,
    DependencyError,
    RawBar,
)

PARQUET_BATCH_SIZE = 2048
PARQUET_MEMORY_LIMIT = "256MB"
_FILE_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")
_YEAR_RE = re.compile(r"(?:^|[^0-9])((?:19|20)\d{2})(?:[^0-9]|$)")


@dataclass(frozen=True)
class DatasetFile:
    """One local source file selected by an adapter."""

    file_key: str
    path: Path
    relative_path: str
    declared_date: Optional[date] = None
    metadata: dict[str, Any] = field(default_factory=dict)


def _catalog_descriptor(key: str, **overrides: Any) -> DatasetDescriptor:
    record = dict(DATASET_CATALOG[key])
    defaults = {
        "provider_id": record["provider_id"],
        "dataset_id": record["dataset_id"],
        "title": record["title"],
        "source_url": record["source_url"],
        "license_name": record["license_name"],
        "license_url": record["license_url"],
        "license_notes": record["license_notes"],
        "permission_status": record["permission_status"],
        "permission_notes": f"{record['license_notes']} {record['underlying_rights']}",
        "adjustment_basis": record["adjustment_basis"],
        "corporate_action_notes": record["corporate_action_notes"],
        "bar_interval": "1m",
        "timestamp_convention": "minute_start",
        "timestamp_zone": "Asia/Kolkata",
        "price_unit": "rupees",
        "volume_semantics": "shares",
        "source_label": record["provider_id"],
        "source_revision": record.get("revision"),
        "survivorship_bias": False,
        "annotation": "",
        "extra": {
            "license_summary": record["license_summary"],
            "underlying_rights": record["underlying_rights"],
            "permission_flags": dict(record["permission_flags"]),
            "watchlist_verified": record["watchlist_verified"],
            "index_verified": record["index_verified"],
            "watchlist_notes": record["watchlist_notes"],
        },
    }
    defaults.update(overrides)
    return DatasetDescriptor(**defaults)


def _root_path(source: Path | str) -> Path:
    path = Path(source)
    if not path.exists():
        raise DatasetFormatError(f"Local dataset snapshot does not exist: {path}")
    return path


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name


def _duckdb_connect():
    try:
        import duckdb  # type: ignore
    except ImportError as exc:  # pragma: no cover - depends on optional install
        raise DependencyError(
            "DuckDB is required for Parquet dataset adapters. Install the optional "
            "'duckdb' package in the local virtual environment."
        ) from exc
    con = duckdb.connect(database=":memory:")
    try:
        con.execute("SET threads=1")
        con.execute(f"SET memory_limit='{PARQUET_MEMORY_LIMIT}'")
    except Exception:
        pass
    return con


def _quote_ident(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def _parquet_description(con, path: Path, label: str) -> dict[str, str]:
    try:
        rows = con.execute("DESCRIBE SELECT * FROM read_parquet(?)", [str(path)]).fetchall()
    except Exception as exc:
        raise DatasetFormatError(f"Corrupt or unreadable Parquet file {label}: {exc}") from exc
    return {str(row[0]): str(row[1]) for row in rows}


def _resolve_columns(available: dict[str, str], required: tuple[str, ...],
                     label: str) -> dict[str, str]:
    lower = {name.lower(): name for name in available}
    missing = [name for name in required if name.lower() not in lower]
    if missing:
        raise DatasetFormatError(
            f"Parquet file {label} is missing required columns: {', '.join(missing)}"
        )
    return {name: lower[name.lower()] for name in required}


def _duckdb_error(label: str, exc: Exception) -> DatasetFormatError:
    return DatasetFormatError(f"Failed reading Parquet file {label}: {exc}")


def _utc_bounds(filters: DatasetFilters) -> tuple[Optional[datetime], Optional[datetime]]:
    start = end = None
    if filters.from_date is not None:
        start = datetime.combine(filters.from_date, dtime(0, 0), IST).astimezone(timezone.utc)
    if filters.to_date is not None:
        end = datetime.combine(
            filters.to_date + timedelta(days=1), dtime(0, 0), IST
        ).astimezone(timezone.utc)
    return start, end


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def _epoch_micros(value: datetime) -> int:
    """Exact integer microseconds since the Unix epoch (no float round-trip)."""
    delta = value.astimezone(timezone.utc) - _EPOCH
    return (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds


def _timestamp_predicates(
    column: str,
    column_type: str,
    filters: DatasetFilters,
    *,
    label: str,
) -> tuple[list[str], list[Any]]:
    start, end = _utc_bounds(filters)
    if start is None and end is None:
        return [], []
    upper = column_type.upper()
    ident = _quote_ident(column)
    clauses: list[str] = []
    params: list[Any] = []
    if "TIMESTAMP" in upper:
        with_tz = "WITH TIME ZONE" in upper
        for op, value in ((">=", start), ("<", end)):
            if value is None:
                continue
            bound = value if with_tz else value.replace(tzinfo=None, microsecond=0)
            clauses.append(f"{ident} {op} ?")
            params.append(bound)
        return clauses, params
    if any(token in upper for token in ("BIGINT", "UBIGINT", "HUGEINT", "INTEGER")):
        for op, value in ((">=", start), ("<", end)):
            if value is None:
                continue
            clauses.append(f"{ident} {op} ?")
            params.append(_epoch_micros(value))
        return clauses, params
    if upper == "DATE":
        if start is not None:
            clauses.append(f"{ident} >= ?")
            params.append(start.astimezone(IST).date())
        if end is not None:
            clauses.append(f"{ident} <= ?")
            params.append((end - timedelta(microseconds=1)).astimezone(IST).date())
        return clauses, params
    raise DatasetFormatError(
        f"Parquet file {label} has unsupported timestamp column type {column_type!r}"
    )


def _utc_timestamp_value(value: Any, timestamp_zone: str = "UTC") -> Any:
    """Convert Parquet timestamp values into aware UTC or a parseable string."""
    if value is None:
        return None
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            zone = IST if timestamp_zone.upper() in {"ASIA/KOLKATA", "IST"} else timezone.utc
            return value.replace(tzinfo=zone).astimezone(timezone.utc)
        return value.astimezone(timezone.utc)
    if isinstance(value, (int, Decimal)):
        # The published bsakash137 timestamp is integer microseconds since epoch.
        micros = int(value)
        seconds, micro = divmod(micros, 1_000_000)
        return _EPOCH + timedelta(seconds=seconds, microseconds=micro)
    if isinstance(value, float):
        if value != value:  # NaN
            return None
        # Use rounded integer microseconds rather than float division.
        micros = int(round(value))
        seconds, micro = divmod(micros, 1_000_000)
        return _EPOCH + timedelta(seconds=seconds, microseconds=micro)
    if isinstance(value, date):
        return value
    return value


def _exchange_date(value: Any) -> Any:
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            return value.date()
        return value.astimezone(IST).date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return value
    return value


class DatasetAdapter:
    """Base interface for local offline adapters."""

    descriptor: DatasetDescriptor

    def discover(self, source: Path | str, filters: DatasetFilters) -> list[DatasetFile]:
        raise NotImplementedError

    def read_bars(
        self, file: DatasetFile, filters: DatasetFilters
    ) -> Iterator[RawBar]:
        raise NotImplementedError

    def corporate_actions(
        self, source: Path | str, filters: DatasetFilters
    ) -> Optional[dict[str, Any]]:
        return None


class Bsakash137Adapter(DatasetAdapter):
    """Hugging Face ``bsakash137/indian-stock-market-minute-data`` local snapshot.

    ``interval`` selects the minute tree (``minute/*.parquet``) or daily tree
    (``day/*.parquet``). Minute timestamps are UTC minute-start with prices in
    float rupees; daily timestamps are 00:00 IST (18:30 UTC previous day).
    Split/bonus adjusted, not dividend adjusted per the dataset card.
    """

    def __init__(self, interval: str = "minute"):
        if interval not in {"minute", "daily"}:
            raise DatasetError("interval must be 'minute' or 'daily'")
        self.interval = interval
        if interval == "minute":
            self.descriptor = _catalog_descriptor(
                "hf_bsakash137",
                bar_interval="1m",
                timestamp_convention="minute_start",
                timestamp_zone="UTC",
                price_unit="rupees",
                volume_semantics="shares; 0 for indices",
                source_label="hf_bsakash137_minute",
                survivorship_bias=True,
                annotation="Minute shards are filtered in DuckDB by symbol and date.",
                extra={
                    **DATASET_CATALOG["hf_bsakash137"]["schema"],
                    "license_summary": DATASET_CATALOG["hf_bsakash137"]["license_summary"],
                    "underlying_rights": DATASET_CATALOG["hf_bsakash137"]["underlying_rights"],
                    "permission_flags": dict(DATASET_CATALOG["hf_bsakash137"]["permission_flags"]),
                    "watchlist_verified": True,
                    "index_verified": True,
                    "watchlist_notes": DATASET_CATALOG["hf_bsakash137"]["watchlist_notes"],
                },
            )
        else:
            self.descriptor = _catalog_descriptor(
                "hf_bsakash137",
                bar_interval="1d",
                timestamp_convention="exchange_date",
                timestamp_zone="Asia/Kolkata",
                price_unit="rupees",
                volume_semantics="shares; 0 for indices (volume unavailable)",
                source_label="hf_bsakash137_daily",
                survivorship_bias=True,
                annotation=(
                    "Daily bars are stamped 00:00 IST in the source; the normalizer "
                    "maps them to their IST exchange date and stores 00:00 UTC."
                ),
                extra={
                    **DATASET_CATALOG["hf_bsakash137"]["schema"],
                    "license_summary": DATASET_CATALOG["hf_bsakash137"]["license_summary"],
                    "underlying_rights": DATASET_CATALOG["hf_bsakash137"]["underlying_rights"],
                    "permission_flags": dict(DATASET_CATALOG["hf_bsakash137"]["permission_flags"]),
                    "watchlist_verified": True,
                    "index_verified": True,
                    "watchlist_notes": DATASET_CATALOG["hf_bsakash137"]["watchlist_notes"],
                },
            )

    def discover(self, source: Path | str, filters: DatasetFilters) -> list[DatasetFile]:
        root = _root_path(source)
        if root.is_file():
            if root.suffix.lower() != ".parquet":
                raise DatasetFormatError("bsakash137 source must be a .parquet file or snapshot directory")
            return [DatasetFile(root.name, root, root.name)]
        tree = root / ("minute" if self.interval == "minute" else "day")
        if tree.is_dir():
            files = sorted(tree.glob("*.parquet"))
        else:
            other = root / ("day" if self.interval == "minute" else "minute")
            if other.is_dir():
                raise DatasetFormatError(
                    f"bsakash137 snapshot has no {tree.name}/ directory for interval {self.interval!r}"
                )
            files = sorted(root.glob("*.parquet"))
        if not files:
            raise DatasetFormatError(
                f"No Parquet shards found for bsakash137 {self.interval} under {root}"
            )
        return [
            DatasetFile(_relative(root, path), path, _relative(root, path),
                        metadata={"interval": self.interval})
            for path in files
        ]

    def read_bars(self, file: DatasetFile, filters: DatasetFilters) -> Iterator[RawBar]:
        con = _duckdb_connect()
        label = file.relative_path
        try:
            columns = _parquet_description(con, file.path, label)
            wanted = _resolve_columns(
                columns,
                ("symbol", "timestamp", "open", "high", "low", "close", "volume"),
                label,
            )
            ts_type = columns[wanted["timestamp"]]
            select = ", ".join(
                f"{_quote_ident(wanted[name])} AS {_quote_ident(name)}"
                for name in ("symbol", "timestamp", "open", "high", "low", "close", "volume")
            )
            clauses: list[str] = []
            params: list[Any] = []
            if filters.symbols:
                placeholders = ",".join("?" for _ in filters.symbols)
                clauses.append(f"{_quote_ident(wanted['symbol'])} IN ({placeholders})")
                params.extend(filters.symbols)
            ts_clauses, ts_params = _timestamp_predicates(
                wanted["timestamp"], ts_type, filters, label=label
            )
            clauses.extend(ts_clauses)
            params.extend(ts_params)
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = f"SELECT {select} FROM read_parquet(?){where}"
            try:
                cursor = con.execute(sql, [str(file.path), *params])
                names = [item[0] for item in cursor.description]
            except Exception as exc:
                raise _duckdb_error(label, exc) from exc
            while True:
                try:
                    batch = cursor.fetchmany(PARQUET_BATCH_SIZE)
                except Exception as exc:
                    raise _duckdb_error(label, exc) from exc
                if not batch:
                    break
                for row in batch:
                    values = dict(zip(names, row))
                    yield RawBar(
                        source_symbol=str(values["symbol"]).strip() if values["symbol"] is not None else "",
                        timestamp=_utc_timestamp_value(
                            values["timestamp"], self.descriptor.timestamp_zone
                        ),
                        open=values["open"],
                        high=values["high"],
                        low=values["low"],
                        close=values["close"],
                        volume=values["volume"],
                        unit="rupees",
                        declared_date=None,
                    )
        finally:
            con.close()


class MsxIndiaAdapter(DatasetAdapter):
    """Hugging Face ``Juhimishra/msx-india-nifty50`` gzip CSV snapshot.

    Layout: ``days/YYYY/YYYY-MM-DD.csv.gz`` with columns
    ``symbol,time,open,high,low,close,volume``. Prices are integer paise;
    ``time`` is minute-start IST; prices are split/bonus/dividend adjusted.
    """

    def __init__(self):
        self.descriptor = _catalog_descriptor(
            "msx_india",
            bar_interval="1m",
            timestamp_convention="minute_start",
            timestamp_zone="Asia/Kolkata",
            price_unit="paise",
            volume_semantics="shares; 0 for indices (volume unavailable)",
            source_label="hf_msx_india",
            survivorship_bias=True,
            annotation=(
                "Gzip CSV files are streamed one row at a time. The optional "
                "traded/YYYY.json sidecar is not applied; bars retain their "
                "published adjusted basis."
            ),
            extra={
                **DATASET_CATALOG["msx_india"]["schema"],
                "license_summary": DATASET_CATALOG["msx_india"]["license_summary"],
                "underlying_rights": DATASET_CATALOG["msx_india"]["underlying_rights"],
                "permission_flags": dict(DATASET_CATALOG["msx_india"]["permission_flags"]),
                "watchlist_verified": True,
                "index_verified": True,
                "watchlist_notes": DATASET_CATALOG["msx_india"]["watchlist_notes"],
            },
        )

    def discover(self, source: Path | str, filters: DatasetFilters) -> list[DatasetFile]:
        root = _root_path(source)
        if root.is_file():
            paths = [root]
            base = root.parent
        else:
            base = root
            paths = sorted((root / "days").glob("*/*.csv.gz")) if (root / "days").is_dir() else []
            if not paths:
                paths = sorted(root.rglob("*.csv.gz"))
            if not paths:
                paths = sorted(root.rglob("*.csv"))
        selected: list[DatasetFile] = []
        for path in paths:
            match = _FILE_DATE_RE.search(path.name)
            declared = None
            if match:
                try:
                    declared = date.fromisoformat(match.group(1))
                except ValueError:
                    declared = None
            if declared is not None:
                if filters.from_date and declared < filters.from_date:
                    continue
                if filters.to_date and declared > filters.to_date:
                    continue
            rel = _relative(base, path)
            selected.append(DatasetFile(
                rel, path, rel, declared_date=declared,
                metadata={"interval": "1m", "compressed": path.suffix.lower() == ".gz"},
            ))
        if not selected:
            raise DatasetFormatError(f"No MSX CSV files found under {root}")
        return selected

    def _open_text(self, path: Path):
        if path.suffix.lower() == ".gz":
            return gzip.open(path, mode="rt", encoding="utf-8-sig", newline="")
        return path.open(mode="r", encoding="utf-8-sig", newline="")

    def read_bars(self, file: DatasetFile, filters: DatasetFilters) -> Iterator[RawBar]:
        try:
            stream = self._open_text(file.path)
        except OSError as exc:
            raise DatasetFormatError(f"Cannot open MSX CSV {file.relative_path}: {exc}") from exc
        with stream:
            reader = csv.DictReader(stream)
            required = {"symbol", "time", "open", "high", "low", "close", "volume"}
            try:
                fieldnames = {str(name).strip() for name in (reader.fieldnames or [])}
            except (OSError, EOFError, UnicodeError, csv.Error) as exc:
                raise DatasetFormatError(
                    f"Corrupt or truncated MSX gzip CSV {file.relative_path}: {exc}"
                ) from exc
            if not required.issubset(fieldnames):
                raise DatasetFormatError(
                    f"MSX CSV {file.relative_path} is missing required columns: "
                    f"{', '.join(sorted(required - fieldnames))}"
                )
            try:
                for raw_row in reader:
                    row = {str(k).strip(): v for k, v in raw_row.items() if k is not None}
                    symbol = str(row.get("symbol") or "").strip()
                    if filters.symbols and symbol not in filters.symbols:
                        continue
                    file_date = file.declared_date
                    row_date = None
                    raw_date = row.get("date")
                    if raw_date:
                        try:
                            row_date = date.fromisoformat(str(raw_date).strip()[:10])
                        except ValueError:
                            yield RawBar(
                                source_symbol=symbol,
                                timestamp=None,
                                open=row.get("open"),
                                high=row.get("high"),
                                low=row.get("low"),
                                close=row.get("close"),
                                volume=row.get("volume"),
                                unit="paise",
                                declared_date=None,
                                issue_kind="invalid_timestamp",
                                issue_message=f"invalid date value {raw_date!r}",
                            )
                            continue
                    session_date = row_date or file_date
                    time_text = str(row.get("time") or "").strip()
                    timestamp: Any = None
                    issue_kind = None
                    issue_message = ""
                    if not time_text:
                        issue_kind = "invalid_timestamp"
                        issue_message = "missing time value"
                    elif session_date is None:
                        issue_kind = "invalid_timestamp"
                        issue_message = "no exchange date available for row"
                    else:
                        try:
                            if "T" in time_text or " " in time_text:
                                parsed = datetime.fromisoformat(time_text.replace("Z", "+00:00"))
                                if parsed.tzinfo is None or parsed.utcoffset() is None:
                                    parsed = parsed.replace(tzinfo=IST)
                            else:
                                parsed_time = (
                                    datetime.strptime(time_text, "%H:%M:%S").time()
                                    if time_text.count(":") == 2
                                    else datetime.strptime(time_text, "%H:%M").time()
                                )
                                parsed = datetime.combine(session_date, parsed_time, IST)
                            timestamp = parsed.astimezone(timezone.utc)
                        except ValueError as exc:
                            issue_kind = "invalid_timestamp"
                            issue_message = f"invalid time value {time_text!r}: {exc}"
                    yield RawBar(
                        source_symbol=symbol,
                        timestamp=timestamp,
                        open=row.get("open"),
                        high=row.get("high"),
                        low=row.get("low"),
                        close=row.get("close"),
                        volume=row.get("volume"),
                        unit="paise",
                        declared_date=row_date or file_date,
                        issue_kind=issue_kind,
                        issue_message=issue_message,
                    )
            except DatasetFormatError:
                raise
            except (OSError, EOFError, UnicodeError, csv.Error) as exc:
                raise DatasetFormatError(
                    f"Corrupt or truncated MSX gzip CSV {file.relative_path}: {exc}"
                ) from exc


class TejhqAdapter(DatasetAdapter):
    """TejHQ ``tejhq/indian-markets`` end-of-day Parquet snapshot.

    ``adjustment`` is ``raw`` (unadjusted OHLC) or ``adjusted`` (OHLC scaled by
    ``adj_factor_cumulative`` from ``prices_adjusted``). Raw and adjusted
    imports carry distinct adjustment bases and cannot be mixed in one research
    database for the same instrument.
    """

    def __init__(self, exchange: str = "nse", adjustment: str = "raw"):
        exchange = str(exchange).lower()
        adjustment = str(adjustment).lower()
        if exchange not in {"nse", "bse"}:
            raise DatasetError("TejHQ exchange must be 'nse' or 'bse'")
        if adjustment not in {"raw", "adjusted"}:
            raise DatasetError("TejHQ adjustment must be 'raw' or 'adjusted'")
        self.exchange = exchange
        self.adjustment = adjustment
        basis = "unadjusted" if adjustment == "raw" else "split_bonus_dividend_demerger_adjusted"
        annotation = (
            "Raw exchange bhavcopy fields in rupees; unadjusted."
            if adjustment == "raw"
            else (
                "Derived from prices_adjusted: open/high/low/close are multiplied "
                "by adj_factor_cumulative into decimal rupees before the single "
                "paise conversion; volume is left on its published basis."
            )
        )
        self.descriptor = _catalog_descriptor(
            "tejhq",
            adjustment_basis=basis,
            bar_interval="1d",
            timestamp_convention="exchange_date",
            timestamp_zone="Asia/Kolkata",
            price_unit="rupees",
            volume_semantics="shares (published volume; not price-adjusted)",
            source_label=f"hf_tejhq_{exchange}_{adjustment}",
            exchange=exchange.upper(),
            survivorship_bias=False,
            annotation=annotation,
            extra={
                **DATASET_CATALOG["tejhq"]["schema"],
                "license_summary": DATASET_CATALOG["tejhq"]["license_summary"],
                "underlying_rights": DATASET_CATALOG["tejhq"]["underlying_rights"],
                "permission_flags": dict(DATASET_CATALOG["tejhq"]["permission_flags"]),
                "watchlist_verified": False,
                "index_verified": False,
                "watchlist_notes": DATASET_CATALOG["tejhq"]["watchlist_notes"],
                "adjustment_mode": adjustment,
                "exchange": exchange.upper(),
                "adjustment_formula": (
                    None if adjustment == "raw"
                    else "OHLC * adj_factor_cumulative (decimal); volume unchanged"
                ),
            },
        )

    def discover(self, source: Path | str, filters: DatasetFilters) -> list[DatasetFile]:
        root = _root_path(source)
        if root.is_file():
            if root.suffix.lower() != ".parquet":
                raise DatasetFormatError("TejHQ source must be a Parquet file or snapshot directory")
            candidates = [root]
            base = root.parent
        else:
            base = root
            if self.adjustment == "raw":
                exchange_dir = root / self.exchange
                candidates = []
                if exchange_dir.is_dir():
                    candidates.extend(sorted(exchange_dir.glob("year=*/*.parquet")))
                    candidates.extend(sorted(exchange_dir.glob("*.parquet")))
            else:
                adjusted_dir = root / "prices_adjusted"
                if adjusted_dir.is_dir():
                    candidates = sorted(
                        path for path in adjusted_dir.rglob("*.parquet")
                        if path.stem.startswith(f"{self.exchange}_")
                        or path.parent.name == self.exchange
                    )
                else:
                    candidates = sorted(
                        path for path in root.glob(f"{self.exchange}_*.parquet")
                    )
            # Stable unique order.
            seen = set()
            unique = []
            for path in sorted(candidates):
                resolved = path.resolve()
                if resolved not in seen:
                    seen.add(resolved)
                    unique.append(path)
            candidates = unique
        selected: list[DatasetFile] = []
        for path in candidates:
            match = _YEAR_RE.search(path.stem) or _YEAR_RE.search(str(path.parent))
            year = int(match.group(1)) if match else None
            if year is not None:
                if filters.from_date and year < filters.from_date.year:
                    continue
                if filters.to_date and year > filters.to_date.year:
                    continue
            rel = _relative(base, path)
            selected.append(DatasetFile(
                rel, path, rel,
                metadata={"exchange": self.exchange, "adjustment": self.adjustment, "year": year},
            ))
        if not selected:
            raise DatasetFormatError(
                f"No TejHQ {self.adjustment} Parquet files found for {self.exchange} under {root}"
            )
        return selected

    def read_bars(self, file: DatasetFile, filters: DatasetFilters) -> Iterator[RawBar]:
        con = _duckdb_connect()
        label = file.relative_path
        try:
            columns = _parquet_description(con, file.path, label)
            required = (
                "date", "symbol", "series", "isin", "open", "high",
                "low", "close", "volume",
            )
            if self.adjustment == "adjusted":
                required = required + ("adj_factor_cumulative",)
            wanted = _resolve_columns(columns, required, label)
            if self.adjustment == "adjusted":
                if "adj_close" in {name.lower() for name in columns}:
                    wanted.update(_resolve_columns(columns, ("adj_close",), label))
                select_names = [
                    "date", "symbol", "series", "isin", "open", "high", "low",
                    "close", "volume", "adj_factor_cumulative",
                ] + (["adj_close"] if "adj_close" in wanted else [])
            else:
                select_names = [
                    "date", "symbol", "series", "isin", "open", "high", "low",
                    "close", "volume",
                ]
            select = ", ".join(
                f"{_quote_ident(wanted[name])} AS {_quote_ident(name)}"
                for name in select_names
            )
            clauses: list[str] = []
            params: list[Any] = []
            if filters.symbols:
                placeholders = ",".join("?" for _ in filters.symbols)
                clauses.append(f"{_quote_ident(wanted['symbol'])} IN ({placeholders})")
                params.extend(filters.symbols)
            date_type = columns[wanted["date"]].upper()
            date_ident = _quote_ident(wanted["date"])
            if "TIMESTAMP" in date_type:
                if filters.from_date is not None:
                    clauses.append(f"{date_ident} >= ?")
                    params.append(datetime.combine(filters.from_date, dtime(0, 0)))
                if filters.to_date is not None:
                    clauses.append(f"{date_ident} < ?")
                    params.append(datetime.combine(filters.to_date + timedelta(days=1), dtime(0, 0)))
            elif date_type == "DATE":
                if filters.from_date is not None:
                    clauses.append(f"{date_ident} >= ?")
                    params.append(filters.from_date)
                if filters.to_date is not None:
                    clauses.append(f"{date_ident} <= ?")
                    params.append(filters.to_date)
            elif "VARCHAR" in date_type:
                if filters.from_date is not None:
                    clauses.append(f"{date_ident} >= ?")
                    params.append(filters.from_date.isoformat())
                if filters.to_date is not None:
                    clauses.append(f"{date_ident} <= ?")
                    params.append(filters.to_date.isoformat())
            else:
                raise DatasetFormatError(
                    f"TejHQ file {label} has unsupported date column type {date_type!r}"
                )
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            sql = f"SELECT {select} FROM read_parquet(?){where}"
            try:
                cursor = con.execute(sql, [str(file.path), *params])
                names = [item[0] for item in cursor.description]
            except Exception as exc:
                raise _duckdb_error(label, exc) from exc
            while True:
                try:
                    batch = cursor.fetchmany(PARQUET_BATCH_SIZE)
                except Exception as exc:
                    raise _duckdb_error(label, exc) from exc
                if not batch:
                    break
                for row in batch:
                    values = dict(zip(names, row))
                    source_symbol = str(values["symbol"]).strip() if values["symbol"] is not None else ""
                    session_date = _exchange_date(values["date"])
                    issue_kind = None
                    issue_message = ""
                    open_value = values["open"]
                    high_value = values["high"]
                    low_value = values["low"]
                    close_value = values["close"]
                    if self.adjustment == "adjusted":
                        factor = values["adj_factor_cumulative"]
                        try:
                            decimal_factor = Decimal(str(factor))
                            if not decimal_factor.is_finite() or decimal_factor <= 0:
                                raise InvalidOperation("factor must be positive and finite")
                            if any(v is None for v in (open_value, high_value, low_value, close_value)):
                                raise InvalidOperation("missing OHLC value")
                            raw_close = Decimal(str(close_value))
                            expected_adj_close = raw_close * decimal_factor
                            published_adj_close = values.get("adj_close")
                            if published_adj_close is not None:
                                published = Decimal(str(published_adj_close))
                                tolerance = max(
                                    Decimal("0.02"),
                                    abs(expected_adj_close) * Decimal("0.0001"),
                                )
                                if (
                                    not published.is_finite()
                                    or abs(published - expected_adj_close) > tolerance
                                ):
                                    raise InvalidOperation(
                                        "adj_close is inconsistent with close * adj_factor_cumulative"
                                    )
                            open_value = Decimal(str(open_value)) * decimal_factor
                            high_value = Decimal(str(high_value)) * decimal_factor
                            low_value = Decimal(str(low_value)) * decimal_factor
                            close_value = expected_adj_close
                        except (InvalidOperation, ValueError, TypeError) as exc:
                            issue_kind = "invalid_adjustment_factor"
                            issue_message = f"invalid adjustment factor {factor!r}: {exc}"
                    yield RawBar(
                        source_symbol=source_symbol,
                        timestamp=session_date,
                        open=open_value,
                        high=high_value,
                        low=low_value,
                        close=close_value,
                        volume=values["volume"],
                        unit="rupees",
                        declared_date=session_date if isinstance(session_date, date) else None,
                        isin=str(values.get("isin")).strip() if values.get("isin") is not None else None,
                        series=str(values.get("series")).strip() if values.get("series") is not None else None,
                        issue_kind=issue_kind,
                        issue_message=issue_message,
                    )
        finally:
            con.close()

    def corporate_actions(
        self, source: Path | str, filters: DatasetFilters
    ) -> Optional[dict[str, Any]]:
        root = _root_path(source)
        if root.is_file():
            return None
        action_dir = root / "actions"
        if not action_dir.is_dir():
            return None
        files = sorted(
            path for path in action_dir.rglob("*.parquet")
            if path.stem.startswith(f"{self.exchange}_")
            or path.parent.name == self.exchange
        )
        if not files:
            return None
        con = _duckdb_connect()
        by_symbol: dict[str, list[dict[str, Any]]] = {}
        file_keys: list[str] = []
        try:
            for path in files:
                rel = _relative(root, path)
                columns = _parquet_description(con, path, rel)
                lower_columns = {name.lower(): name for name in columns}
                wanted = _resolve_columns(
                    columns,
                    ("symbol", "ex_date", "type"),
                    rel,
                )
                optional_names = [
                    name for name in (
                        "record_date", "ratio_num", "ratio_den", "cash_amount",
                        "face_value_from", "face_value_to", "raw_subject",
                    ) if name in lower_columns
                ]
                select_names = ["symbol", "ex_date", "type", *optional_names]
                reference = {**wanted, **{name: lower_columns[name] for name in optional_names}}
                select = ", ".join(
                    f"{_quote_ident(reference[name])} AS {_quote_ident(name)}"
                    for name in select_names
                )
                clauses: list[str] = []
                params: list[Any] = []
                if filters.symbols:
                    clauses.append(
                        f"{_quote_ident(wanted['symbol'])} IN ({','.join('?' for _ in filters.symbols)})"
                    )
                    params.extend(filters.symbols)
                date_col = wanted["ex_date"]
                date_type = columns[date_col].upper()
                date_ident = _quote_ident(date_col)
                if "TIMESTAMP" in date_type:
                    if filters.from_date is not None:
                        clauses.append(f"{date_ident} >= ?")
                        params.append(datetime.combine(filters.from_date, dtime(0, 0)))
                    if filters.to_date is not None:
                        clauses.append(f"{date_ident} < ?")
                        params.append(datetime.combine(filters.to_date + timedelta(days=1), dtime(0, 0)))
                elif date_type == "DATE":
                    if filters.from_date is not None:
                        clauses.append(f"{date_ident} >= ?")
                        params.append(filters.from_date)
                    if filters.to_date is not None:
                        clauses.append(f"{date_ident} <= ?")
                        params.append(filters.to_date)
                elif "VARCHAR" in date_type:
                    if filters.from_date is not None:
                        clauses.append(f"{date_ident} >= ?")
                        params.append(filters.from_date.isoformat())
                    if filters.to_date is not None:
                        clauses.append(f"{date_ident} <= ?")
                        params.append(filters.to_date.isoformat())
                else:
                    raise DatasetFormatError(
                        f"TejHQ actions file {rel} has unsupported date column type {date_type!r}"
                    )
                where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
                try:
                    cursor = con.execute(
                        f"SELECT {select} FROM read_parquet(?){where}",
                        [str(path), *params],
                    )
                    names = [item[0] for item in cursor.description]
                except Exception as exc:
                    raise _duckdb_error(rel, exc) from exc
                while True:
                    try:
                        batch = cursor.fetchmany(PARQUET_BATCH_SIZE)
                    except Exception as exc:
                        raise _duckdb_error(rel, exc) from exc
                    if not batch:
                        break
                    for row in batch:
                        values = dict(zip(names, row))
                        symbol = str(values.get("symbol") or "").strip()
                        if not symbol:
                            continue
                        ex_date = _exchange_date(values.get("ex_date"))
                        record_date = _exchange_date(values.get("record_date"))
                        item = {
                            "ex_date": ex_date.isoformat() if isinstance(ex_date, date) else ex_date,
                            "record_date": record_date.isoformat() if isinstance(record_date, date) else record_date,
                            "type": values.get("type"),
                            "ratio_num": values.get("ratio_num"),
                            "ratio_den": values.get("ratio_den"),
                            "cash_amount": str(values.get("cash_amount")) if values.get("cash_amount") is not None else None,
                            "face_value_from": str(values.get("face_value_from")) if values.get("face_value_from") is not None else None,
                            "face_value_to": str(values.get("face_value_to")) if values.get("face_value_to") is not None else None,
                            "raw_subject": values.get("raw_subject"),
                            "source_file": rel,
                        }
                        by_symbol.setdefault(symbol, []).append(item)
                file_keys.append(rel)
        finally:
            con.close()
        return {
            "provider_id": self.descriptor.provider_id,
            "exchange": self.descriptor.exchange,
            "by_symbol": by_symbol,
            "files": file_keys,
        }


class AuthorizedCsvAdapter(DatasetAdapter):
    """Operator-authorized local minute CSV import.

    Required columns are ``symbol,token,timestamp,unit,open,high,low,close,
    volume`` (optionally ``date``, ``instrument_type`` and
    ``adjustment_basis``). Each row must declare ``unit`` as ``rupees`` or
    ``paise`` and carry a timezone-aware minute-start timestamp. Files are
    streamed; no network access is involved.
    """

    def __init__(
        self,
        *,
        adjustment_basis: str = "unadjusted",
        timestamp_convention: str = "minute_start",
    ):
        adjustment_basis = str(adjustment_basis or "").strip()
        if not adjustment_basis:
            raise DatasetError("Authorized CSV requires an explicit adjustment basis")
        if timestamp_convention not in {"minute_start", "minute_end"}:
            raise DatasetError("timestamp_convention must be 'minute_start' or 'minute_end'")
        self.adjustment_basis = adjustment_basis
        self.descriptor = _catalog_descriptor(
            "authorized_csv",
            adjustment_basis=adjustment_basis,
            corporate_action_notes=(
                f"Operator-declared adjustment basis: {adjustment_basis}. "
                "No automatic corporate-action adjustment is applied."
            ),
            bar_interval="1m",
            timestamp_convention=timestamp_convention,
            timestamp_zone="per_row_offset",
            price_unit="per_row",
            volume_semantics="shares; 0 for indices (volume unavailable)",
            source_label="operator_csv",
            annotation="Streaming local CSV import with explicit per-row unit.",
            extra={
                "columns": DATASET_CATALOG["authorized_csv"]["schema"]["columns"],
                "adjustment_basis": adjustment_basis,
                "license_summary": DATASET_CATALOG["authorized_csv"]["license_summary"],
                "underlying_rights": DATASET_CATALOG["authorized_csv"]["underlying_rights"],
                "permission_flags": dict(DATASET_CATALOG["authorized_csv"]["permission_flags"]),
                "watchlist_verified": False,
                "index_verified": False,
                "watchlist_notes": DATASET_CATALOG["authorized_csv"]["watchlist_notes"],
            },
        )

    def discover(self, source: Path | str, filters: DatasetFilters) -> list[DatasetFile]:
        root = _root_path(source)
        if root.is_file():
            paths = [root]
            base = root.parent
        else:
            base = root
            paths = sorted(
                path for path in root.rglob("*")
                if path.is_file() and (
                    path.name.lower().endswith(".csv") or path.name.lower().endswith(".csv.gz")
                )
            )
        if not paths:
            raise DatasetFormatError(f"No CSV files found under {root}")
        return [
            DatasetFile(
                _relative(base, path), path, _relative(base, path),
                metadata={"compressed": path.name.lower().endswith(".gz")},
            )
            for path in paths
        ]

    def _open_text(self, path: Path):
        if path.name.lower().endswith(".gz"):
            return gzip.open(path, mode="rt", encoding="utf-8-sig", newline="")
        return path.open(mode="r", encoding="utf-8-sig", newline="")

    def read_bars(self, file: DatasetFile, filters: DatasetFilters) -> Iterator[RawBar]:
        try:
            stream = self._open_text(file.path)
        except OSError as exc:
            raise DatasetFormatError(f"Cannot open authorized CSV {file.relative_path}: {exc}") from exc
        with stream:
            reader = csv.DictReader(stream)
            required = {
                "symbol", "token", "timestamp", "unit", "open", "high", "low",
                "close", "volume",
            }
            try:
                fieldnames = {str(name).strip() for name in (reader.fieldnames or [])}
            except (OSError, EOFError, UnicodeError, csv.Error) as exc:
                raise DatasetFormatError(
                    f"Corrupt or truncated authorized CSV {file.relative_path}: {exc}"
                ) from exc
            if not required.issubset(fieldnames):
                raise DatasetFormatError(
                    f"Authorized CSV {file.relative_path} is missing required columns: "
                    f"{', '.join(sorted(required - fieldnames))}"
                )
            try:
                for raw_row in reader:
                    row = {str(k).strip(): v for k, v in raw_row.items() if k is not None}
                    symbol = str(row.get("symbol") or "").strip()
                    if filters.symbols and symbol not in filters.symbols:
                        continue
                    token = str(row.get("token") or "").strip() or None
                    declared_date = None
                    issue_kind = None
                    issue_message = ""
                    raw_date = str(row.get("date") or "").strip()
                    if raw_date:
                        try:
                            declared_date = date.fromisoformat(raw_date[:10])
                        except ValueError as exc:
                            issue_kind = "invalid_timestamp"
                            issue_message = f"invalid date value {raw_date!r}: {exc}"
                    row_basis = str(row.get("adjustment_basis") or "").strip()
                    if row_basis and row_basis != self.adjustment_basis:
                        issue_kind = "invalid_adjustment_basis"
                        issue_message = (
                            f"row adjustment_basis {row_basis!r} does not match import "
                            f"basis {self.adjustment_basis!r}"
                        )
                    yield RawBar(
                        source_symbol=symbol,
                        timestamp=str(row.get("timestamp") or "").strip(),
                        open=row.get("open"),
                        high=row.get("high"),
                        low=row.get("low"),
                        close=row.get("close"),
                        volume=row.get("volume"),
                        unit=str(row.get("unit") or "").strip() or None,
                        token=token,
                        declared_date=declared_date,
                        issue_kind=issue_kind,
                        issue_message=issue_message,
                    )
            except DatasetFormatError:
                raise
            except (OSError, EOFError, UnicodeError, csv.Error) as exc:
                raise DatasetFormatError(
                    f"Corrupt or truncated authorized CSV {file.relative_path}: {exc}"
                ) from exc


def create_adapter(provider: str, **options: Any) -> DatasetAdapter:
    """Create an adapter from a provider key used by the CLI/catalog."""
    key = str(provider or "").strip().lower()
    aliases = {
        "bsakash137": "hf_bsakash137",
        "huggingface_bsakash137": "hf_bsakash137",
        "parquet_minute": "hf_bsakash137",
        "msx": "msx_india",
        "huggingface_msx": "msx_india",
        "juhimishra": "msx_india",
        "tejhq_indian_markets": "tejhq",
        "huggingface_tejhq": "tejhq",
        "csv": "authorized_csv",
        "authorized-csv": "authorized_csv",
    }
    key = aliases.get(key, key)
    if key == "hf_bsakash137":
        return Bsakash137Adapter(interval=options.get("interval", "minute"))
    if key == "msx_india":
        return MsxIndiaAdapter()
    if key == "tejhq":
        return TejhqAdapter(
            exchange=options.get("exchange", "nse"),
            adjustment=options.get("adjustment", "raw"),
        )
    if key == "authorized_csv":
        return AuthorizedCsvAdapter(
            adjustment_basis=options.get("adjustment_basis", "unadjusted"),
            timestamp_convention=options.get("timestamp_convention", "minute_start"),
        )
    raise DatasetError(f"Unknown dataset provider {provider!r}")
