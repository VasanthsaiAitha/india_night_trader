"""Offline synthetic-fixture tests for historical dataset import/validation."""

import contextlib
import csv
import gzip
import io
import json
import shutil
import sqlite3
import sys
import tempfile
import tracemalloc
import unittest
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.core.market_time import IST
from backend.market_data.cache import HOLDOUT_FROM, HistoricalCache
from backend.market_data.datasets import adapters as adapters_module
from backend.market_data.datasets.adapters import (
    AuthorizedCsvAdapter,
    Bsakash137Adapter,
    MsxIndiaAdapter,
    TejhqAdapter,
    create_adapter,
)
from backend.market_data.datasets.backtest import run_research_backtest
from backend.market_data.datasets.catalog import WATCHLIST_SYMBOLS, phase1_summary
from backend.market_data.datasets.cli import main as cli_main
from backend.market_data.datasets.identity import (
    default_symbol_map,
    expand_symbol_filters,
    load_symbol_map,
    normalize_symbol_map,
)
from backend.market_data.datasets.importer import (
    build_research_report,
    export_research_report,
    import_dataset,
)
from backend.market_data.datasets.models import (
    AuthorizationError,
    DatasetDescriptor,
    DatasetError,
    DatasetFilters,
    DatasetFormatError,
    HoldoutBoundaryError,
    InstrumentSpec,
    NormalizationError,
    ProvenanceConflictError,
    UnsafeDatabaseError,
)
from backend.market_data.datasets.normalize import normalize_raw_bar
from backend.market_data.datasets.research_db import OWNER_MARKER, ResearchDatabase

try:
    import duckdb  # noqa: F401
    DUCKDB_AVAILABLE = True
except ImportError:  # pragma: no cover
    DUCKDB_AVAILABLE = False

UTC = timezone.utc
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
SESSION_DAYS = (date(2026, 11, 2), date(2026, 11, 3), date(2026, 11, 4))


def minute_utc(day, index=0):
    return (
        datetime.combine(day, time(9, 15), IST) + timedelta(minutes=index)
    ).astimezone(UTC)


def epoch_micros(value):
    delta = value.astimezone(UTC) - EPOCH
    return (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds


def csv_row(
    day,
    index,
    *,
    symbol="RELIANCE-EQ",
    token="NSE-RELIANCE",
    unit="rupees",
    price=100.0,
    volume=1000,
    timestamp=None,
):
    open_value = price
    high_value = price + 0.5
    low_value = price - 0.5
    close_value = price + 0.25
    if unit == "paise":
        def scale(value):
            return int(round(value * 100))
        open_text = str(scale(open_value))
        high_text = str(scale(high_value))
        low_text = str(scale(low_value))
        close_text = str(scale(close_value))
    else:
        open_text = f"{open_value:.2f}"
        high_text = f"{high_value:.2f}"
        low_text = f"{low_value:.2f}"
        close_text = f"{close_value:.2f}"
    return {
        "symbol": symbol,
        "token": token,
        "timestamp": timestamp or minute_utc(day, index).isoformat(),
        "unit": unit,
        "open": open_text,
        "high": high_text,
        "low": low_text,
        "close": close_text,
        "volume": str(volume),
        "date": day.isoformat(),
    }


def make_session_rows(days, symbol="RELIANCE-EQ", token="NSE-RELIANCE",
                      count=375, unit="rupees", price=100.0):
    rows = []
    for day in days:
        for index in range(count):
            rows.append(csv_row(
                day, index, symbol=symbol, token=token, unit=unit,
                price=price + index * 0.02,
            ))
    return rows


def write_csv(path, rows, fieldnames=None):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = list(fieldnames or [
        "symbol", "token", "timestamp", "unit", "open", "high", "low",
        "close", "volume", "date",
    ])
    if any("adjustment_basis" in row for row in rows) and "adjustment_basis" not in fields:
        fields.append("adjustment_basis")
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path


def write_duckdb_parquet(path, ddl, rows):
    import duckdb
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    try:
        con.execute(f"CREATE TABLE t ({ddl})")
        if rows:
            placeholders = ",".join("?" for _ in rows[0])
            con.executemany(f"INSERT INTO t VALUES ({placeholders})", rows)
        target = path.as_posix().replace("'", "''")
        con.execute(f"COPY t TO '{target}' (FORMAT PARQUET)")
    finally:
        con.close()
    return path


def write_msx_day(root, day, rows):
    path = Path(root) / "days" / str(day.year) / f"{day.isoformat()}.csv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["symbol", "time", "open", "high", "low", "close", "volume"])
        for row in rows:
            writer.writerow(row)
    return path


class CatalogIdentityTests(unittest.TestCase):
    def test_phase1_summary_is_metadata_only_and_fail_closed(self):
        summary = phase1_summary()
        self.assertEqual(summary["verified_on"], "2026-12-31")
        self.assertIn("no snapshot bulk download", summary["method"])
        for key in ("hf_bsakash137", "msx_india", "tejhq", "authorized_csv"):
            record = summary["datasets"][key]
            self.assertTrue(record["license_notes"])
            self.assertTrue(record["underlying_rights"])
            self.assertEqual(
                set(record["permission_flags"]),
                {"local_retention_confirmed", "backtesting_confirmed",
                 "redistribution_confirmed"},
            )
            self.assertFalse(any(record["permission_flags"].values()), key)
        self.assertTrue(summary["datasets"]["hf_bsakash137"]["watchlist_verified"])
        self.assertTrue(summary["datasets"]["msx_india"]["index_verified"])
        self.assertFalse(summary["datasets"]["tejhq"]["index_verified"])
        self.assertIn("CONDITIONAL_GO", summary["datasets"]["tejhq"]["permission_status"])

    def test_watchlist_and_index_alias_mapping(self):
        self.assertEqual(len(WATCHLIST_SYMBOLS), 14)
        mapping = default_symbol_map()
        for base in WATCHLIST_SYMBOLS:
            self.assertIn(base, mapping)
            self.assertIn(f"{base}-EQ", mapping)
            self.assertEqual(mapping[base].symbol, f"{base}-EQ")
            self.assertEqual(mapping[base].instrument_type, "equity")
        self.assertEqual(mapping["NIFTY 50"].symbol, "NIFTY")
        self.assertEqual(mapping["NIFTY BANK"].symbol, "BANKNIFTY")
        self.assertEqual(mapping["INDIA VIX"].instrument_type, "index")
        expanded = expand_symbol_filters(("BANKNIFTY",), mapping)
        self.assertEqual(expanded, ("BANKNIFTY", "NIFTY BANK"))
        self.assertIsNone(expand_symbol_filters(None, mapping))
        with self.assertRaises(DatasetError):
            expand_symbol_filters(("MISSING",), mapping)

    def test_symbol_map_validation_and_loader(self):
        with self.assertRaises(DatasetError):
            normalize_symbol_map({"REL": {"symbol": "REL-EQ"}})
        with self.assertRaises(DatasetError):
            normalize_symbol_map({"REL": {"symbol": "REL-EQ", "token": "bad token"}})
        with self.assertRaises(DatasetError):
            normalize_symbol_map({"REL": {"symbol": "REL-EQ", "token": "1",
                                          "instrument_type": "future"}})
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "map.json"
            path.write_text(json.dumps({
                "symbols": {
                    "RELIANCE": {"symbol": "RELIANCE-EQ", "token": "1",
                                 "name": "RELIANCE", "isin": "INE002A01018"}
                }
            }), encoding="utf-8")
            loaded = load_symbol_map(path)
            self.assertEqual(loaded["RELIANCE"].token, "1")
            self.assertEqual(loaded["RELIANCE"].isin, "INE002A01018")

    def test_adapter_factory_rejects_unknown_and_invalid_options(self):
        with self.assertRaises(DatasetError):
            create_adapter("unknown-provider")
        with self.assertRaises(DatasetError):
            create_adapter("tejhq", exchange="mcx")
        with self.assertRaises(DatasetError):
            create_adapter("tejhq", adjustment="unknown")
        with self.assertRaises(DatasetError):
            create_adapter("bsakash137", interval="weekly")
        with self.assertRaises(DatasetError):
            create_adapter("authorized_csv", adjustment_basis="")


class NormalizationTests(unittest.TestCase):
    def descriptor(self, **options):
        return create_adapter("authorized_csv", **options).descriptor

    def test_intraday_timestamp_units_and_single_conversion(self):
        descriptor = self.descriptor()
        row = {
            "source_symbol": "RELIANCE-EQ", "timestamp": minute_utc(SESSION_DAYS[0], 0),
            "open": "100.00", "high": "100.50", "low": "99.50", "close": "100.25",
            "volume": "1000", "unit": "rupees",
        }
        bar = normalize_raw_bar(
            adapters_module.RawBar(**row), descriptor,
            symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(bar.candle.open, 10000)
        self.assertEqual(bar.candle.close, 10025)
        self.assertEqual(bar.session_date, SESSION_DAYS[0])
        self.assertEqual(bar.minute_index, 0)
        self.assertEqual(bar.candle.trade_timestamp.astimezone(IST).hour, 9)
        self.assertEqual(bar.candle.trade_timestamp.astimezone(IST).minute, 15)

        paise_row = dict(row, unit="paise", open="10000", high="10050",
                         low="9950", close="10025")
        paise_bar = normalize_raw_bar(
            adapters_module.RawBar(**paise_row), descriptor,
            symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(paise_bar.candle.open, 10000)
        self.assertEqual(paise_bar.declared_unit, "paise")

    def test_minute_end_convention_shifts_back_one_minute(self):
        descriptor = self.descriptor(timestamp_convention="minute_end")
        timestamp = minute_utc(SESSION_DAYS[0], 1)  # 09:16 is end of 09:15 bar
        raw = adapters_module.RawBar(
            source_symbol="RELIANCE-EQ", timestamp=timestamp,
            open=100, high=101, low=99, close=100.5, volume=10, unit="rupees",
        )
        bar = normalize_raw_bar(
            raw, descriptor, symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(bar.minute_index, 0)
        self.assertEqual(bar.candle.trade_timestamp, minute_utc(SESSION_DAYS[0], 0))

    def test_daily_timestamp_maps_to_ist_exchange_date(self):
        descriptor = create_adapter("bsakash137", interval="daily").descriptor
        # Daily bars are published stamped 00:00 IST = 18:30 UTC previous day.
        published = datetime.combine(SESSION_DAYS[0], time(0, 0), IST).astimezone(UTC)
        raw = adapters_module.RawBar(
            source_symbol="RELIANCE", timestamp=published,
            open=100, high=101, low=99, close=100.5, volume=10, unit="rupees",
        )
        bar = normalize_raw_bar(
            raw, descriptor, symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(bar.session_date, SESSION_DAYS[0])
        self.assertFalse(bar.intraday)
        self.assertEqual(
            bar.candle.trade_timestamp,
            datetime.combine(SESSION_DAYS[0], time(0, 0), tzinfo=UTC),
        )
        with self.assertRaises(NormalizationError) as ctx:
            normalize_raw_bar(
                adapters_module.RawBar(
                    source_symbol="RELIANCE",
                    timestamp=datetime.combine(SESSION_DAYS[0], time(0, 0)),
                    open=100, high=101, low=99, close=100.5, volume=10,
                    unit="rupees",
                ),
                descriptor, symbol="RELIANCE-EQ", token="NSE-RELIANCE",
            )
        self.assertEqual(ctx.exception.kind, "invalid_timestamp")

    def test_unit_volume_price_and_ohlc_validation(self):
        descriptor = self.descriptor()
        base = {
            "source_symbol": "RELIANCE-EQ",
            "timestamp": minute_utc(SESSION_DAYS[0], 0),
            "open": "100.00", "high": "100.50", "low": "99.50", "close": "100.25",
            "volume": "1000", "unit": "rupees",
        }

        def fail(**changes):
            row = dict(base, **changes)
            with self.assertRaises(NormalizationError) as ctx:
                normalize_raw_bar(
                    adapters_module.RawBar(**row), descriptor,
                    symbol="RELIANCE-EQ", token="NSE-RELIANCE",
                )
            return ctx.exception.kind

        self.assertEqual(fail(unit=None), "invalid_price_unit")
        self.assertEqual(fail(unit="dollars"), "invalid_price_unit")
        self.assertEqual(fail(unit="paise", open="100.25"), "invalid_price")
        self.assertEqual(fail(open="0"), "invalid_price")
        self.assertEqual(fail(high="99.00"), "invalid_ohlc")
        self.assertEqual(fail(volume="-1"), "negative_volume")
        self.assertEqual(fail(volume="1.5"), "invalid_volume")
        self.assertEqual(fail(volume=None), "missing_volume")
        self.assertEqual(fail(volume=""), "missing_volume")
        self.assertEqual(fail(timestamp=minute_utc(SESSION_DAYS[0], 0).replace(second=1)),
                         "invalid_timestamp")
        self.assertEqual(fail(declared_date=date(2026, 11, 3)), "invalid_timestamp")
        self.assertEqual(
            fail(timestamp=datetime.combine(SESSION_DAYS[0], time(9, 14), IST).astimezone(UTC)),
            "outside_regular_session",
        )
        self.assertEqual(
            fail(timestamp=datetime.combine(SESSION_DAYS[0], time(15, 30), IST).astimezone(UTC)),
            "outside_regular_session",
        )
        self.assertEqual(
            fail(timestamp=minute_utc(date(2026, 11, 10), 0)),
            "outside_regular_session",  # Diwali-Balipratipada holiday
        )
        self.assertEqual(
            fail(timestamp=minute_utc(HOLDOUT_FROM, 0)), "holdout_excluded"
        )
        self.assertEqual(fail(issue_kind="invalid_adjustment_basis"), "invalid_adjustment_basis")

    def test_index_zero_volume_is_unavailable_not_negative(self):
        descriptor = self.descriptor()
        base = {
            "source_symbol": "NIFTY BANK",
            "timestamp": minute_utc(SESSION_DAYS[0], 0),
            "open": "25000.00", "high": "25100.00", "low": "24900.00",
            "close": "25050.00", "volume": "0", "unit": "rupees",
        }
        bar = normalize_raw_bar(
            adapters_module.RawBar(**base), descriptor,
            symbol="BANKNIFTY", token="IDX-BANKNIFTY", instrument_type="index",
        )
        self.assertEqual(bar.candle.volume, 0)
        self.assertTrue(bar.volume_unavailable)
        for volume_value in ("-1", "not-a-number"):
            with self.subTest(volume=volume_value):
                row = dict(base, volume=volume_value)
                with self.assertRaises(NormalizationError) as ctx:
                    normalize_raw_bar(
                        adapters_module.RawBar(**row), descriptor,
                        symbol="BANKNIFTY", token="IDX-BANKNIFTY",
                        instrument_type="index",
                    )
                self.assertEqual(ctx.exception.kind, "negative_volume"
                                 if volume_value == "-1" else "invalid_volume")


@unittest.skipUnless(DUCKDB_AVAILABLE, "duckdb optional dependency not installed")
class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_bsakash_minute_parquet_filtering_and_batch_reading(self):
        rows = [
            ("RELIANCE", epoch_micros(minute_utc(SESSION_DAYS[0], 0)),
             100.0, 101.0, 99.0, 100.5, 1000, 0),
            ("RELIANCE", epoch_micros(minute_utc(SESSION_DAYS[0], 1)),
             100.5, 102.0, 100.0, 101.5, 1200, 0),
            ("TCS", epoch_micros(minute_utc(SESSION_DAYS[0], 0)),
             3500.0, 3510.0, 3490.0, 3505.0, 500, 0),
            ("RELIANCE", epoch_micros(minute_utc(SESSION_DAYS[1], 0)),
             101.5, 103.0, 101.0, 102.5, 1300, 0),
        ]
        write_duckdb_parquet(
            self.root / "minute" / "train-00000.parquet",
            "symbol VARCHAR, timestamp BIGINT, open FLOAT, high FLOAT, low FLOAT, "
            "close FLOAT, volume BIGINT, oi BIGINT",
            rows,
        )
        adapter = Bsakash137Adapter("minute")
        filters = DatasetFilters(
            symbols=("RELIANCE",), from_date=SESSION_DAYS[0], to_date=SESSION_DAYS[0]
        )
        files = adapter.discover(self.root, filters)
        self.assertEqual(len(files), 1)
        with mock.patch.object(adapters_module, "PARQUET_BATCH_SIZE", 1):
            bars = list(adapter.read_bars(files[0], filters))
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].source_symbol, "RELIANCE")
        self.assertEqual(bars[0].unit, "rupees")
        self.assertEqual(bars[0].timestamp, minute_utc(SESSION_DAYS[0], 0))
        self.assertEqual(bars[1].timestamp, minute_utc(SESSION_DAYS[0], 1))

        daily_root = self.root / "daily_snapshot"
        write_duckdb_parquet(
            daily_root / "day" / "train-00000.parquet",
            "symbol VARCHAR, timestamp TIMESTAMPTZ, open FLOAT, high FLOAT, low FLOAT, "
            "close FLOAT, volume BIGINT, oi BIGINT",
            [
                ("RELIANCE", datetime.combine(SESSION_DAYS[0], time(0, 0), IST),
                 100.0, 101.0, 99.0, 100.5, 5000, 0),
            ],
        )
        daily = Bsakash137Adapter("daily")
        daily_filters = DatasetFilters(from_date=SESSION_DAYS[0], to_date=SESSION_DAYS[0])
        daily_files = daily.discover(daily_root, daily_filters)
        daily_bars = list(daily.read_bars(daily_files[0], daily_filters))
        self.assertEqual(len(daily_bars), 1)
        normalized = normalize_raw_bar(
            daily_bars[0], daily.descriptor,
            symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(normalized.session_date, SESSION_DAYS[0])
        self.assertFalse(normalized.intraday)

    def test_bsakash_parquet_corruption_is_reported(self):
        bad = self.root / "minute" / "train-00000.parquet"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_bytes(b"not a parquet file")
        adapter = Bsakash137Adapter("minute")
        files = adapter.discover(self.root, DatasetFilters())
        with self.assertRaises(DatasetFormatError):
            list(adapter.read_bars(files[0], DatasetFilters()))

    def test_msx_gzip_streaming_filters_and_corruption(self):
        root = self.root / "msx"
        write_msx_day(root, SESSION_DAYS[0], [
            ("RELIANCE", "09:15", 10000, 10050, 9950, 10025, 1000),
            ("RELIANCE", "09:16", 10025, 10100, 10000, 10050, 1100),
            ("TCS", "09:15", 350000, 350500, 349500, 350000, 500),
        ])
        write_msx_day(root, SESSION_DAYS[1], [
            ("RELIANCE", "09:15", 10050, 10100, 10000, 10075, 1200),
        ])
        adapter = MsxIndiaAdapter()
        filters = DatasetFilters(
            symbols=("RELIANCE",), from_date=SESSION_DAYS[0], to_date=SESSION_DAYS[0]
        )
        files = adapter.discover(root, filters)
        self.assertEqual([file.declared_date for file in files], [SESSION_DAYS[0]])
        bars = list(adapter.read_bars(files[0], filters))
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].source_symbol, "RELIANCE")
        self.assertEqual(bars[0].timestamp, minute_utc(SESSION_DAYS[0], 0))
        self.assertEqual(bars[0].declared_date, SESSION_DAYS[0])
        self.assertEqual(bars[0].unit, "paise")
        self.assertEqual(str(bars[0].open), "10000")
        normalized = normalize_raw_bar(
            bars[0], adapter.descriptor,
            symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(normalized.candle.open, 10000)
        self.assertEqual(normalized.minute_index, 0)

        # Invalid time value is surfaced as a typed row issue, not a crash.
        bad_day = SESSION_DAYS[2]
        write_msx_day(root, bad_day, [
            ("RELIANCE", "25:99", 10000, 10050, 9950, 10025, 1000),
        ])
        bad_files = adapter.discover(
            root, DatasetFilters(from_date=bad_day, to_date=bad_day)
        )
        bad_bars = list(adapter.read_bars(bad_files[0], DatasetFilters()))
        self.assertEqual(len(bad_bars), 1)
        self.assertEqual(bad_bars[0].issue_kind, "invalid_timestamp")

        corrupt = root / "days" / "2026" / "2026-11-05.csv.gz"
        corrupt.parent.mkdir(parents=True, exist_ok=True)
        payload = gzip.compress(
            b"symbol,time,open,high,low,close,volume\nRELIANCE,09:15,1,2,0,1,10\n" * 50
        )
        corrupt.write_bytes(payload[: len(payload) // 2])
        with self.assertRaises(DatasetFormatError):
            files = adapter.discover(root, DatasetFilters(from_date=date(2026, 11, 5),
                                                           to_date=date(2026, 11, 5)))
            list(adapter.read_bars(files[0], DatasetFilters()))

        missing_cols = root / "bad_columns.csv"
        missing_cols.write_text("symbol,time,open\nRELIANCE,09:15,1\n", encoding="utf-8")
        bad_adapter = MsxIndiaAdapter()
        bad_file = adapters_module.DatasetFile("bad", missing_cols, "bad_columns.csv")
        with self.assertRaises(DatasetFormatError):
            list(bad_adapter.read_bars(bad_file, DatasetFilters()))

    def test_tejhq_raw_adjusted_actions_and_corruption(self):
        root = self.root / "tejhq"
        raw_rows = [
            (SESSION_DAYS[0], "RELIANCE", "EQ", "INE002A01018", "Reliance",
             100.0, 101.0, 99.0, 100.0, 100.0, 99.0, 100000, 1000000.0, 500),
            (SESSION_DAYS[1], "RELIANCE", "EQ", "INE002A01018", "Reliance",
             100.0, 102.0, 99.5, 101.0, 101.0, 100.0, 120000, 1200000.0, 600),
        ]
        raw_ddl = (
            "date DATE, symbol VARCHAR, series VARCHAR, isin VARCHAR, name VARCHAR, "
            "open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, last DOUBLE, "
            "prev_close DOUBLE, volume BIGINT, turnover DOUBLE, trades BIGINT"
        )
        write_duckdb_parquet(root / "nse" / "year=2026" / "nse_2026.parquet",
                             raw_ddl, raw_rows)
        adjusted_rows = [
            (day, symbol, series, isin, name, open_, high, low, close, last,
             prev_close, volume, turnover, trades, 2.0, close * 2.0)
            for (day, symbol, series, isin, name, open_, high, low, close, last,
                 prev_close, volume, turnover, trades) in raw_rows
        ]
        write_duckdb_parquet(
            root / "prices_adjusted" / "nse_2026.parquet",
            raw_ddl + ", adj_factor_cumulative DOUBLE, adj_close DOUBLE",
            adjusted_rows,
        )
        write_duckdb_parquet(
            root / "actions" / "nse_2026.parquet",
            "exchange VARCHAR, symbol VARCHAR, isin VARCHAR, company VARCHAR, "
            "ex_date DATE, record_date DATE, type VARCHAR, ratio_num BIGINT, "
            "ratio_den BIGINT, cash_amount DOUBLE, face_value_from DOUBLE, "
            "face_value_to DOUBLE, raw_subject VARCHAR",
            [
                ("NSE", "RELIANCE", "INE002A01018", "Reliance",
                 SESSION_DAYS[0], SESSION_DAYS[0], "SPLIT", 1, 2, None, 10.0, 5.0,
                 "Face value split"),
            ],
        )
        filters = DatasetFilters(
            symbols=("RELIANCE",), from_date=SESSION_DAYS[0], to_date=SESSION_DAYS[0]
        )
        raw_adapter = TejhqAdapter("nse", "raw")
        raw_files = raw_adapter.discover(root, filters)
        self.assertEqual(len(raw_files), 1)
        raw_bars = list(raw_adapter.read_bars(raw_files[0], filters))
        self.assertEqual(len(raw_bars), 1)
        raw_norm = normalize_raw_bar(
            raw_bars[0], raw_adapter.descriptor,
            symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(raw_norm.candle.open, 10000)
        self.assertEqual(raw_norm.session_date, SESSION_DAYS[0])
        self.assertIn("unadjusted", raw_adapter.descriptor.adjustment_basis)

        adjusted_adapter = TejhqAdapter("nse", "adjusted")
        adjusted_files = adjusted_adapter.discover(root, filters)
        self.assertEqual(len(adjusted_files), 1)
        adjusted_bars = list(adjusted_adapter.read_bars(adjusted_files[0], filters))
        self.assertEqual(len(adjusted_bars), 1)
        adjusted_norm = normalize_raw_bar(
            adjusted_bars[0], adjusted_adapter.descriptor,
            symbol="RELIANCE-EQ", token="NSE-RELIANCE",
        )
        self.assertEqual(adjusted_norm.candle.open, 20000)
        self.assertEqual(adjusted_norm.candle.close, 20000)
        self.assertEqual(adjusted_norm.candle.volume, 100000)
        self.assertEqual(adjusted_adapter.descriptor.adjustment_basis,
                         "split_bonus_dividend_demerger_adjusted")

        actions = raw_adapter.corporate_actions(root, filters)
        self.assertEqual(actions["files"], ["actions/nse_2026.parquet"])
        self.assertEqual(actions["by_symbol"]["RELIANCE"][0]["type"], "SPLIT")
        self.assertEqual(actions["by_symbol"]["RELIANCE"][0]["ratio_num"], 1)

        # Inconsistent adj_close and non-positive factor are flagged per row.
        bad_adjusted = write_duckdb_parquet(
            self.root / "bad_adj.parquet",
            raw_ddl + ", adj_factor_cumulative DOUBLE, adj_close DOUBLE",
            [
                (SESSION_DAYS[0], "RELIANCE", "EQ", "INE002A01018", "Reliance",
                 100.0, 101.0, 99.0, 100.0, 100.0, 99.0, 100000, 1000000.0, 500,
                 2.0, 999.0),
                (SESSION_DAYS[0], "TCS", "EQ", "INE467B01029", "TCS",
                 3500.0, 3510.0, 3490.0, 3500.0, 3500.0, 3490.0, 500, 1000.0, 10,
                 0.0, 3500.0),
            ],
        )
        bad_file = adapters_module.DatasetFile("bad", bad_adjusted, "bad_adj.parquet")
        bad_bars = list(adjusted_adapter.read_bars(bad_file, DatasetFilters()))
        self.assertTrue(all(bar.issue_kind == "invalid_adjustment_factor"
                            for bar in bad_bars))

        corrupt = self.root / "corrupt.parquet"
        corrupt.write_bytes(b"garbage")
        with self.assertRaises(DatasetFormatError):
            list(raw_adapter.read_bars(
                adapters_module.DatasetFile("c", corrupt, "corrupt.parquet"),
                DatasetFilters(),
            ))

    def test_authorized_csv_adapter_per_row_units_and_issues(self):
        path = self.root / "authorized.csv"
        rows = [
            csv_row(SESSION_DAYS[0], 0, symbol="RELIANCE-EQ", token="NSE-RELIANCE",
                    unit="rupees"),
            csv_row(SESSION_DAYS[0], 1, symbol="RELIANCE-EQ", token="NSE-RELIANCE",
                    unit="paise"),
            csv_row(SESSION_DAYS[0], 2, symbol="TCS-EQ", token="NSE-TCS", unit="rupees"),
        ]
        write_csv(path, rows, fieldnames=[
            "symbol", "token", "timestamp", "unit", "open", "high", "low",
            "close", "volume", "date",
        ])
        adapter = AuthorizedCsvAdapter(adjustment_basis="unadjusted")
        files = adapter.discover(path, DatasetFilters())
        bars = list(adapter.read_bars(
            files[0], DatasetFilters(symbols=("RELIANCE-EQ",))
        ))
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].unit, "rupees")
        self.assertEqual(bars[1].unit, "paise")
        self.assertTrue(bars[0].declared_date == SESSION_DAYS[0])

        invalid_path = self.root / "authorized_invalid.csv"
        bad = csv_row(SESSION_DAYS[0], 0, symbol="RELIANCE-EQ", token="NSE-RELIANCE")
        bad["date"] = "not-a-date"
        write_csv(invalid_path, [bad])
        files = adapter.discover(invalid_path, DatasetFilters())
        bars = list(adapter.read_bars(files[0], DatasetFilters()))
        self.assertEqual(bars[0].issue_kind, "invalid_timestamp")

        missing = self.root / "missing.csv"
        missing.write_text("symbol,token\nRELIANCE-EQ,NSE-RELIANCE\n", encoding="utf-8")
        files = adapter.discover(missing, DatasetFilters())
        with self.assertRaises(DatasetFormatError):
            list(adapter.read_bars(files[0], DatasetFilters()))


class ImporterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "research.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def _import_csv(self, rows, *, name="minutes.csv", filters=None, note="synthetic test",
                    apply_revisions=False, db=None, symbol_map=None, options=None):
        path = write_csv(self.root / name, rows)
        return import_dataset(
            path, db or self.db_path,
            provider="authorized_csv",
            authorization_note=note,
            filters=filters,
            symbol_map=symbol_map,
            apply_revisions=apply_revisions,
            adapter_options=options or {"adjustment_basis": "unadjusted"},
        )

    def test_exact_import_report_restart_and_db_safety(self):
        rows = make_session_rows(SESSION_DAYS[:2], count=375)
        result = self._import_csv(rows)
        self.assertEqual(result["files_processed"], 1)
        self.assertEqual(result["files_skipped"], 0)
        self.assertEqual(result["stored"], 750)
        report = result["symbols"]["RELIANCE-EQ"]
        self.assertEqual(report["actual_candles"], 750)
        self.assertEqual(report["expected_candles"], 750)
        self.assertEqual(report["expected_session_count"], 2)
        self.assertEqual(report["missing_minutes"], 0)
        self.assertEqual(report["replay_eligibility"], "exact")
        self.assertTrue(report["exact_replay"])
        self.assertTrue(report["approximate_replay"])
        provenance = report["source_provenance"]
        self.assertEqual(provenance["provider_id"], "operator_csv")
        self.assertEqual(provenance["adjustment_basis"], "unadjusted")
        self.assertEqual(provenance["holdout_from"], "2026-12-04")
        self.assertEqual(provenance["import_id"], result["import_id"])
        self.assertEqual(
            provenance["permission_flags"]["backtesting_confirmed"], False
        )

        with ResearchDatabase(self.db_path, create=False) as research:
            owner = research.query_one(
                "SELECT value FROM dataset_meta WHERE key='owner'"
            )["value"]
            self.assertEqual(owner, OWNER_MARKER)
            count = research.query_one("SELECT COUNT(*) AS n FROM candles")["n"]
            self.assertEqual(count, 750)
            file_row = research.query_one(
                "SELECT status, sha256, relative_path FROM dataset_files"
            )
            self.assertEqual(file_row["status"], "completed")
            self.assertEqual(len(file_row["sha256"]), 64)
        # The unchanged HistoricalCache/backtester can open the owned file.
        with HistoricalCache(self.db_path) as cache:
            loaded = cache.load_candles("RELIANCE-EQ", "NSE-RELIANCE")
            self.assertEqual(len(loaded), 750)
            self.assertEqual(cache.data_version(), result["import_id"])

        second = self._import_csv(rows)
        self.assertEqual(second["import_id"], result["import_id"])
        self.assertEqual(second["files_processed"], 0)
        self.assertEqual(second["files_skipped"], 1)
        self.assertEqual(second["stored"], 0)
        self.assertEqual(second["summary"]["stored"], 750)
        self.assertEqual(second["summary"]["files_skipped"], 1)
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(
                research.query_one("SELECT COUNT(*) AS n FROM candles")["n"], 750
            )

        exported = self.root / "report.json"
        export_research_report(self.db_path, exported)
        exported_payload = json.loads(exported.read_text(encoding="utf-8"))
        self.assertEqual(exported_payload["import_id"], result["import_id"])
        self.assertIn("RELIANCE-EQ", exported_payload["symbols"])

        # Production paths are refused even before connecting.
        with self.assertRaises(UnsafeDatabaseError):
            ResearchDatabase(
                Path(__file__).resolve().parents[1]
                / "output" / "market-data" / "historical_cache.sqlite3"
            )
        unrelated = self.root / "unrelated.sqlite3"
        conn = sqlite3.connect(unrelated)
        try:
            conn.execute("CREATE TABLE sample (id INTEGER)")
            conn.commit()
        finally:
            conn.close()
        with self.assertRaises(UnsafeDatabaseError):
            ResearchDatabase(unrelated)
        corrupt_file = self.root / "not_sqlite.sqlite3"
        corrupt_file.write_bytes(b"not sqlite")
        with self.assertRaises(UnsafeDatabaseError):
            ResearchDatabase(corrupt_file)

    def test_quality_report_collects_duplicates_invalid_rows_and_holdout(self):
        rows = make_session_rows(SESSION_DAYS[:1], count=375)
        day = SESSION_DAYS[1]
        for index in range(3):
            rows.append(csv_row(day, index))
        duplicate = csv_row(day, 0)
        rows.append(duplicate)
        conflicting = csv_row(day, 1)
        conflicting["close"] = "100.40"
        rows.append(conflicting)
        # Faulty rows.
        invalid_ohlc = csv_row(day, 10)
        invalid_ohlc["high"] = "90.00"
        rows.append(invalid_ohlc)
        negative_volume = csv_row(day, 11)
        negative_volume["volume"] = "-5"
        rows.append(negative_volume)
        missing_volume = csv_row(day, 12)
        missing_volume["volume"] = ""
        rows.append(missing_volume)
        invalid_volume = csv_row(day, 13)
        invalid_volume["volume"] = "1.5"
        rows.append(invalid_volume)
        bad_unit = csv_row(day, 14)
        bad_unit["unit"] = "dollars"
        rows.append(bad_unit)
        bad_seconds = csv_row(day, 15)
        bad_seconds["timestamp"] = minute_utc(day, 15).replace(second=5).isoformat()
        rows.append(bad_seconds)
        bad_session = csv_row(day, 16)
        bad_session["timestamp"] = datetime.combine(
            day, time(9, 14), IST
        ).astimezone(UTC).isoformat()
        rows.append(bad_session)
        holdout = csv_row(HOLDOUT_FROM, 0)
        rows.append(holdout)
        # Adjustment-basis mismatch requires that column in the CSV.
        basis_mismatch = csv_row(day, 17)
        basis_mismatch["adjustment_basis"] = "adjusted"
        rows.append(basis_mismatch)
        invalid_symbol = csv_row(day, 18)
        invalid_symbol["symbol"] = "BAD SYMBOL"
        rows.append(invalid_symbol)
        # Second symbol with only a few bars.
        for index in range(5):
            rows.append(csv_row(SESSION_DAYS[0], index, symbol="TCS-EQ",
                                token="NSE-TCS", price=3500.0))
        fields = [
            "symbol", "token", "timestamp", "unit", "open", "high", "low",
            "close", "volume", "date", "adjustment_basis",
        ]
        result = self._import_csv(rows)
        # Fields list includes optional adjustment_basis; rewrite needed rows with fields.
        self.assertIn("RELIANCE-EQ", result["symbols"])
        report = result["symbols"]["RELIANCE-EQ"]
        self.assertEqual(report["duplicate_timestamps"], 2)
        self.assertEqual(report["conflicting_duplicates"], 1)
        self.assertEqual(report["invalid_ohlc"], 1)
        self.assertEqual(report["negative_volume"], 1)
        self.assertEqual(report["missing_volume"], 2)  # missing + invalid whole number
        self.assertEqual(report["invalid_adjustment"], 1)
        self.assertEqual(report["invalid_timestamp"], 1)
        self.assertEqual(report["outside_regular_session"], 1)
        self.assertEqual(report["replay_eligibility"], "ineligible")
        self.assertFalse(report["exact_replay"])
        self.assertFalse(report["approximate_replay"])
        self.assertEqual(result["summary"]["holdout_excluded"], 1)
        self.assertEqual(result["summary"]["invalid_identity"], 1)
        tcs = result["symbols"]["TCS-EQ"]
        self.assertEqual(tcs["actual_candles"], 5)
        self.assertEqual(tcs["expected_candles"], 375)
        self.assertEqual(tcs["missing_minutes"], 370)
        self.assertEqual(tcs["replay_eligibility"], "approximate")
        self.assertTrue(tcs["approximate_replay"])
        self.assertIn("missing regular-session minutes", " ".join(tcs["replay_reasons"]))
        with ResearchDatabase(self.db_path, create=False) as research:
            held = research.query_one(
                "SELECT COUNT(*) AS n FROM candles WHERE trade_date >= ?",
                (HOLDOUT_FROM.isoformat(),),
            )["n"]
            self.assertEqual(held, 0)


    def test_authorization_holdout_and_date_filters(self):
        rows = make_session_rows(SESSION_DAYS[:1], count=375)
        path = write_csv(self.root / "no_note.csv", rows)
        with self.assertRaises(AuthorizationError):
            import_dataset(
                path, self.db_path, provider="authorized_csv",
                authorization_note="   ",
                adapter_options={"adjustment_basis": "unadjusted"},
            )
        with self.assertRaises(HoldoutBoundaryError):
            import_dataset(
                path, self.db_path, provider="authorized_csv",
                authorization_note="synthetic",
                filters=DatasetFilters(from_date=HOLDOUT_FROM),
                adapter_options={"adjustment_basis": "unadjusted"},
            )
        # Add a holdout-date row; it must be excluded, not stored.
        holdout_row = csv_row(HOLDOUT_FROM, 0)
        rows.append(holdout_row)
        path = write_csv(self.root / "with_holdout.csv", rows)
        result = import_dataset(
            path, self.db_path, provider="authorized_csv",
            authorization_note="synthetic",
            filters=DatasetFilters(to_date=date(2026, 12, 10)),
            adapter_options={"adjustment_basis": "unadjusted"},
        )
        self.assertEqual(result["summary"]["holdout_excluded"], 1)
        report = result["symbols"]["RELIANCE-EQ"]
        self.assertNotIn(HOLDOUT_FROM.isoformat(), report["available_sessions"])
        self.assertEqual(report["expected_session_count"], len(report["missing_sessions"]) + 1)
        self.assertGreater(report["expected_session_count"], 1)
        self.assertEqual(report["actual_candles"], 375)
        self.assertLess(report["expected_candles"], 375 * 30)
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles WHERE trade_date >= ?",
                (HOLDOUT_FROM.isoformat(),),
            )["n"], 0)
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles"
            )["n"], 375)

        # Date filter excludes a session that exists in the same CSV file.
        both_days = make_session_rows(SESSION_DAYS[:2], count=375)
        filtered = self._import_csv(
            both_days, name="two_days.csv",
            filters=DatasetFilters(from_date=SESSION_DAYS[1], to_date=SESSION_DAYS[1]),
            db=self.root / "filtered.sqlite3",
        )
        self.assertGreaterEqual(filtered["summary"]["filtered_out_date"], 375)
        self.assertEqual(filtered["symbols"]["RELIANCE-EQ"]["available_sessions"],
                         [SESSION_DAYS[1].isoformat()])
        self.assertEqual(filtered["symbols"]["RELIANCE-EQ"]["actual_candles"], 375)

    def test_interrupted_import_rolls_back_and_resumes(self):
        rows = make_session_rows(SESSION_DAYS[:1], count=375)
        path = write_csv(self.root / "interrupted.csv", rows)
        original = AuthorizedCsvAdapter.read_bars

        def flaky(self, file, filters):
            for index, raw in enumerate(original(self, file, filters)):
                yield raw
                if index == 4:
                    raise DatasetFormatError("simulated interruption")

        with mock.patch.object(AuthorizedCsvAdapter, "read_bars", flaky):
            with self.assertRaises(DatasetFormatError):
                import_dataset(
                    path, self.db_path, provider="authorized_csv",
                    authorization_note="synthetic",
                    adapter_options={"adjustment_basis": "unadjusted"},
                )
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles")["n"], 0)
            file_row = research.query_one("SELECT status, error FROM dataset_files")
            self.assertEqual(file_row["status"], "failed")
            self.assertIn("simulated interruption", file_row["error"])
            self.assertEqual(research.get_import(
                research.query_one("SELECT import_id FROM dataset_imports")["import_id"]
            )["status"], "failed")
        resumed = import_dataset(
            path, self.db_path, provider="authorized_csv",
            authorization_note="synthetic",
            adapter_options={"adjustment_basis": "unadjusted"},
        )
        self.assertEqual(resumed["files_processed"], 1)
        self.assertEqual(resumed["stored"], 375)
        self.assertEqual(resumed["status"], "completed")
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles")["n"], 375)
            statuses = {row["status"] for row in research.query_all(
                "SELECT status FROM dataset_files")}
            self.assertEqual(statuses, {"completed"})

    def test_revision_logging_and_apply_flag(self):
        day = SESSION_DAYS[0]
        base_rows = [csv_row(day, index, price=100.0 + index) for index in range(3)]
        first = self._import_csv(base_rows, name="revisions.csv")
        self.assertEqual(first["stored"], 3)
        original_close = 10025  # index 0 close 100.25 -> paise

        # Change one candle: second content hash is a new file version.
        revised_rows = [dict(row) for row in base_rows]
        revised_rows[0]["close"] = "100.40"
        second = self._import_csv(revised_rows, name="revisions.csv")
        self.assertEqual(second["stored"], 0)
        report = second["symbols"]["RELIANCE-EQ"]
        self.assertEqual(report["historical_revisions"], 1)
        self.assertEqual(report["revisions_rejected"], 1)
        self.assertEqual(report["actual_candles"], 3)
        with ResearchDatabase(self.db_path, create=False) as research:
            candle = research.query_one(
                "SELECT close FROM candles WHERE trade_timestamp=?",
                (minute_utc(day, 0).isoformat(),),
            )
            self.assertEqual(candle["close"], original_close)
            revision = research.query_one(
                "SELECT action FROM dataset_revisions ORDER BY id LIMIT 1"
            )
            self.assertEqual(revision["action"], "rejected")
        self.assertIn("historical revisions observed", " ".join(report["replay_reasons"]))

        # A later version with apply_revisions=True updates and logs applied.
        revised_again = [dict(row) for row in base_rows]
        revised_again[0]["close"] = "100.45"
        third = self._import_csv(revised_again, name="revisions.csv",
                                 apply_revisions=True)
        report = third["symbols"]["RELIANCE-EQ"]
        self.assertEqual(report["historical_revisions"], 2)
        self.assertEqual(report["revisions_rejected"], 1)
        self.assertEqual(report["revisions_applied"], 1)
        with ResearchDatabase(self.db_path, create=False) as research:
            candle = research.query_one(
                "SELECT close FROM candles WHERE trade_timestamp=?",
                (minute_utc(day, 0).isoformat(),),
            )
            self.assertEqual(candle["close"], 10045)
            actions = [row["action"] for row in research.query_all(
                "SELECT action FROM dataset_revisions ORDER BY id")]
            self.assertEqual(actions, ["rejected", "applied"])

    def test_cross_source_and_adjustment_conflict_rejected(self):
        rows = make_session_rows(SESSION_DAYS[:1], count=10)
        first = self._import_csv(rows, name="source_a.csv")
        self.assertEqual(first["stored"], 10)
        with self.assertRaises(ProvenanceConflictError):
            self._import_csv(
                rows, name="source_a.csv",
                options={"adjustment_basis": "adjusted"},
            )
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles")["n"], 10)
            basis = research.query_one(
                "SELECT adjustment_basis FROM dataset_symbol_provenance"
            )["adjustment_basis"]
            self.assertEqual(basis, "unadjusted")
            statuses = {row["status"] for row in research.query_all(
                "SELECT status FROM dataset_imports WHERE import_id<>?",
                (first["import_id"],),
            )}
            self.assertEqual(statuses, {"failed"})

        # A second provider for the same mapped symbol is rejected as well.
        msx_root = self.root / "msx_conflict"
        write_msx_day(msx_root, SESSION_DAYS[0], [
            ("RELIANCE", "09:15", 10000, 10050, 9950, 10025, 1000),
        ])
        with self.assertRaises(ProvenanceConflictError):
            import_dataset(
                msx_root, self.db_path, provider="msx",
                authorization_note="synthetic",
            )
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles")["n"], 10)
            source_label = research.query_one(
                "SELECT source_label FROM dataset_symbol_provenance"
            )["source_label"]
            self.assertEqual(source_label, "operator_csv")

    def test_unmapped_symbol_handling_and_strict_mode(self):
        msx_root = self.root / "msx_unmapped"
        write_msx_day(msx_root, SESSION_DAYS[0], [
            ("RELIANCE", "09:15", 10000, 10050, 9950, 10025, 1000),
            ("UNKNOWNX", "09:15", 5000, 5050, 4950, 5025, 100),
        ])
        result = import_dataset(
            msx_root, self.db_path, provider="msx",
            authorization_note="synthetic",
        )
        self.assertEqual(result["stored"], 1)
        self.assertEqual(result["summary"]["unmapped_symbol"], 1)
        self.assertEqual(result["summary"]["unmapped_symbols"][0]["source_symbol"],
                         "UNKNOWNX")
        self.assertIn("RELIANCE-EQ", result["symbols"])
        self.assertEqual(result["symbols"]["RELIANCE-EQ"]["actual_candles"], 1)
        strict_db = self.root / "strict.sqlite3"
        with self.assertRaises(DatasetError):
            import_dataset(
                msx_root, strict_db, provider="msx",
                authorization_note="synthetic", strict_symbols=True,
            )
        with ResearchDatabase(strict_db, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles")["n"], 0)

    def test_corrupt_dataset_leaves_no_partial_rows(self):
        msx_root = self.root / "msx_bad"
        path = msx_root / "days" / "2026" / "2026-11-02.csv.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = gzip.compress(
            b"symbol,time,open,high,low,close,volume\n"
            + b"RELIANCE,09:15,10000,10050,9950,10025,1000\n" * 100
        )
        path.write_bytes(payload[: len(payload) // 2])
        with self.assertRaises(DatasetFormatError):
            import_dataset(
                msx_root, self.db_path, provider="msx",
                authorization_note="synthetic",
            )
        with ResearchDatabase(self.db_path, create=False) as research:
            self.assertEqual(research.query_one(
                "SELECT COUNT(*) AS n FROM candles")["n"], 0)
            file_row = research.query_one("SELECT status, error FROM dataset_files")
            self.assertEqual(file_row["status"], "failed")
            self.assertTrue(file_row["error"])

    def test_streaming_import_is_memory_bounded(self):
        # 30 sessions x 375 minutes = 11,250 valid rows (~1.5 MB CSV).
        session_days = []
        cursor = date(2025, 1, 1)
        while len(session_days) < 30:
            if cursor.weekday() < 5:
                session_days.append(cursor)
            cursor += timedelta(days=1)
        rows = make_session_rows(session_days, symbol="STREAM-EQ", token="STREAM", count=375)
        path = write_csv(self.root / "streaming.csv", rows)
        self.assertGreater(path.stat().st_size, 1_000_000)
        tracemalloc.start()
        try:
            result = import_dataset(
                path, self.db_path, provider="authorized_csv",
                authorization_note="synthetic streaming test",
                adapter_options={"adjustment_basis": "unadjusted"},
            )
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(result["stored"], 11250)
        self.assertEqual(result["symbols"]["STREAM-EQ"]["actual_candles"], 11250)
        self.assertEqual(result["symbols"]["STREAM-EQ"]["replay_eligibility"], "exact")
        # Peak Python allocation stays well below loading the row list in memory.
        self.assertLess(peak, 12 * 1024 * 1024)

    def test_daily_dataset_is_ineligible_for_intraday_replay(self):
        adapter = create_adapter("bsakash137", interval="daily")
        # Simulate an adapter-provided daily file through an authorized CSV map
        # is not possible (CSV is minute-only), so use TejHQ/bsakash parquet
        # when DuckDB is available, otherwise test quality builder directly.
        if not DUCKDB_AVAILABLE:
            self.skipTest("duckdb optional dependency not installed")
        root = self.root / "daily_bs"
        write_duckdb_parquet(
            root / "day" / "train-00000.parquet",
            "symbol VARCHAR, timestamp TIMESTAMPTZ, open FLOAT, high FLOAT, low FLOAT, "
            "close FLOAT, volume BIGINT, oi BIGINT",
            [("RELIANCE", datetime.combine(SESSION_DAYS[0], time(0, 0), IST),
              100.0, 101.0, 99.0, 100.5, 5000, 0)],
        )
        result = import_dataset(
            root, self.db_path, provider="bsakash137",
            authorization_note="synthetic daily",
            adapter_options={"interval": "daily"},
        )
        report = result["symbols"]["RELIANCE-EQ"]
        self.assertFalse(report["exact_replay"])
        self.assertFalse(report["approximate_replay"])
        self.assertEqual(report["replay_eligibility"], "ineligible")
        self.assertIn("daily bars", " ".join(report["replay_reasons"]))
        with self.assertRaises(DatasetError):
            run_research_backtest(
                self.db_path, from_date=SESSION_DAYS[0], to_date=SESSION_DAYS[0]
            )


@unittest.skipUnless(DUCKDB_AVAILABLE, "duckdb optional dependency not installed")
class DatasetEndToEndTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.db_path = self.root / "research.sqlite3"

    def tearDown(self):
        self.tmp.cleanup()

    def test_bsakash_and_msx_import_reports(self):
        bs_root = self.root / "bs"
        minute_rows = []
        for index in range(375):
            stamp = epoch_micros(minute_utc(SESSION_DAYS[0], index))
            price = 100.0 + index * 0.02
            minute_rows.append((
                "RELIANCE", stamp, price, price + 0.5, price - 0.5, price + 0.1,
                1000 + index, 0,
            ))
            minute_rows.append((
                "NIFTY BANK", stamp, 25000.0 + index, 25050.0 + index,
                24950.0 + index, 25010.0 + index, 0, 0,
            ))
        write_duckdb_parquet(
            bs_root / "minute" / "train-00000.parquet",
            "symbol VARCHAR, timestamp BIGINT, open FLOAT, high FLOAT, low FLOAT, "
            "close FLOAT, volume BIGINT, oi BIGINT",
            minute_rows,
        )
        result = import_dataset(
            bs_root, self.db_path, provider="bsakash137",
            authorization_note="synthetic bsakash",
        )
        reliance = result["symbols"]["RELIANCE-EQ"]
        self.assertEqual(reliance["actual_candles"], 375)
        self.assertEqual(reliance["replay_eligibility"], "exact")
        self.assertEqual(reliance["source_provenance"]["provider_id"],
                         "huggingface_bsakash137")
        self.assertFalse(
            reliance["source_provenance"]["permission_flags"]["backtesting_confirmed"]
        )
        index_report = result["symbols"]["BANKNIFTY"]
        self.assertEqual(index_report["actual_candles"], 375)
        self.assertEqual(index_report["volume_unavailable_candles"], 375)
        self.assertEqual(index_report["replay_eligibility"], "approximate")
        self.assertFalse(index_report["exact_replay"])

        msx_root = self.root / "msx"
        msx_db = self.root / "msx.sqlite3"
        rows = []
        for index in range(10):
            price = 10000 + index * 5
            rows.append(("RELIANCE", f"09:{15 + index:02d}",
                         price, price + 50, price - 50, price + 25, 1000 + index))
        write_msx_day(msx_root, SESSION_DAYS[0], rows)
        msx_result = import_dataset(
            msx_root, msx_db, provider="msx",
            authorization_note="synthetic msx",
        )
        msx_report = msx_result["symbols"]["RELIANCE-EQ"]
        self.assertEqual(msx_report["actual_candles"], 10)
        self.assertEqual(msx_report["expected_candles"], 375)
        self.assertEqual(msx_report["missing_minutes"], 365)
        self.assertEqual(msx_report["replay_eligibility"], "approximate")
        self.assertEqual(msx_report["source_provenance"]["provider_id"],
                         "huggingface_msx_india")

    def test_tejhq_daily_import_actions_and_conflict(self):
        root = self.root / "tejhq"
        raw_ddl = (
            "date DATE, symbol VARCHAR, series VARCHAR, isin VARCHAR, name VARCHAR, "
            "open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE, last DOUBLE, "
            "prev_close DOUBLE, volume BIGINT, turnover DOUBLE, trades BIGINT"
        )
        raw_rows = [
            (SESSION_DAYS[0], "RELIANCE", "EQ", "INE002A01018", "Reliance",
             100.0, 101.0, 99.0, 100.0, 100.0, 99.0, 100000, 1000000.0, 500),
            (SESSION_DAYS[1], "RELIANCE", "EQ", "INE002A01018", "Reliance",
             100.0, 102.0, 99.5, 101.0, 101.0, 100.0, 120000, 1200000.0, 600),
        ]
        write_duckdb_parquet(root / "nse" / "year=2026" / "nse_2026.parquet",
                             raw_ddl, raw_rows)
        adjusted_rows = [
            (*row, 2.0, row[8] * 2.0) for row in raw_rows
        ]
        write_duckdb_parquet(
            root / "prices_adjusted" / "nse_2026.parquet",
            raw_ddl + ", adj_factor_cumulative DOUBLE, adj_close DOUBLE",
            adjusted_rows,
        )
        write_duckdb_parquet(
            root / "actions" / "nse_2026.parquet",
            "exchange VARCHAR, symbol VARCHAR, isin VARCHAR, company VARCHAR, "
            "ex_date DATE, record_date DATE, type VARCHAR, ratio_num BIGINT, "
            "ratio_den BIGINT, cash_amount DOUBLE, face_value_from DOUBLE, "
            "face_value_to DOUBLE, raw_subject VARCHAR",
            [("NSE", "RELIANCE", "INE002A01018", "Reliance",
              SESSION_DAYS[0], SESSION_DAYS[0], "SPLIT", 1, 2, None, 10.0, 5.0, "split")],
        )
        filters = DatasetFilters(symbols=("RELIANCE",))
        raw_result = import_dataset(
            root, self.db_path, provider="tejhq",
            authorization_note="synthetic tejhq raw",
            filters=filters,
            adapter_options={"exchange": "nse", "adjustment": "raw"},
        )
        raw_report = raw_result["symbols"]["RELIANCE-EQ"]
        self.assertEqual(raw_report["replay_eligibility"], "ineligible")
        self.assertIn("daily bars", " ".join(raw_report["replay_reasons"]))
        self.assertEqual(raw_report["source_provenance"]["adjustment_basis"],
                         "unadjusted")
        action_status = raw_report["corporate_action_adjustment_status"]
        self.assertEqual(action_status["details"][0]["type"], "SPLIT")
        with ResearchDatabase(self.db_path, create=False) as research:
            close = research.query_one(
                "SELECT close FROM candles ORDER BY trade_date LIMIT 1")["close"]
            self.assertEqual(close, 10000)

        with self.assertRaises(ProvenanceConflictError):
            import_dataset(
                root, self.db_path, provider="tejhq",
                authorization_note="synthetic tejhq adjusted",
                filters=filters,
                adapter_options={"exchange": "nse", "adjustment": "adjusted"},
            )
        adjusted_db = self.root / "tejhq_adjusted.sqlite3"
        adjusted_result = import_dataset(
            root, adjusted_db, provider="tejhq",
            authorization_note="synthetic tejhq adjusted",
            filters=filters,
            adapter_options={"exchange": "nse", "adjustment": "adjusted"},
        )
        adjusted_report = adjusted_result["symbols"]["RELIANCE-EQ"]
        self.assertEqual(adjusted_report["source_provenance"]["adjustment_basis"],
                         "split_bonus_dividend_demerger_adjusted")
        with ResearchDatabase(adjusted_db, create=False) as research:
            close = research.query_one(
                "SELECT close FROM candles ORDER BY trade_date LIMIT 1")["close"]
            self.assertEqual(close, 20000)

    def test_end_to_end_import_backtest_and_report(self):
        rows = []
        for day_index, day in enumerate(SESSION_DAYS):
            for index in range(375):
                price = 100.0 + day_index * 2 + index * 0.03
                rows.append(csv_row(day, index, price=price))
        path = write_csv(self.root / "backtest_input.csv", rows)
        imported = import_dataset(
            path, self.db_path, provider="authorized_csv",
            authorization_note="synthetic end-to-end",
            adapter_options={"adjustment_basis": "unadjusted"},
        )
        self.assertEqual(imported["symbols"]["RELIANCE-EQ"]["replay_eligibility"],
                         "exact")
        output = self.root / "reports" / "backtest.json"
        result = run_research_backtest(
            self.db_path,
            from_date=SESSION_DAYS[0],
            to_date=SESSION_DAYS[-1],
            output_path=output,
        )
        self.assertTrue(output.exists())
        saved = json.loads(output.read_text(encoding="utf-8"))
        strategies = saved["backtest"]["strategies"]
        self.assertEqual(set(strategies), {"opening_range", "momentum", "vwap"})
        for name, payload in strategies.items():
            self.assertNotIn("error", payload, name)
            self.assertEqual(payload["days_tested"], 3)
        self.assertEqual(saved["import_id"], imported["import_id"])
        self.assertEqual(saved["holdout_from"], "2026-12-04")
        self.assertEqual(saved["to_date"], SESSION_DAYS[-1].isoformat())
        self.assertIn("RELIANCE-EQ", saved["quality"]["symbols"])
        self.assertIn("RELIANCE-EQ", saved["quality"]["symbols"])
        self.assertEqual(saved["quality"]["symbols"]["RELIANCE-EQ"]
                         ["replay_eligibility"], "exact")
        self.assertEqual(saved["provenance"]["provider_id"], "operator_csv")
        adjusted_db = self.root / "adjusted.sqlite3"
        import_dataset(
            path, adjusted_db, provider="authorized_csv",
            authorization_note="synthetic retrospective adjustment fixture",
            adapter_options={"adjustment_basis": "adjusted"},
        )
        with self.assertRaisesRegex(DatasetError, "requires unadjusted"):
            run_research_backtest(adjusted_db, from_date=SESSION_DAYS[0],
                                  to_date=SESSION_DAYS[-1])

        with self.assertRaises(ValueError):
            run_research_backtest(
                self.db_path,
                from_date=SESSION_DAYS[0],
                to_date=HOLDOUT_FROM,
            )
        with self.assertRaises(FileNotFoundError):
            run_research_backtest(
                self.root / "missing.sqlite3",
                from_date=SESSION_DAYS[0],
                to_date=SESSION_DAYS[-1],
            )

    def test_cli_phase1_import_report_and_backtest(self):
        rows = make_session_rows(SESSION_DAYS[:2], count=375)
        path = write_csv(self.root / "cli.csv", rows)
        phase1_out = self.root / "phase1.json"
        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            rc = cli_main(["phase1", "--output", str(phase1_out)])
        self.assertEqual(rc, 0)
        self.assertTrue(phase1_out.exists())
        self.assertEqual(json.loads(phase1_out.read_text(encoding="utf-8"))
                         ["verified_on"], "2026-12-31")

        report_out = self.root / "cli_report.json"
        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            rc = cli_main([
                "import", "--source", str(path), "--database", str(self.db_path),
                "--provider", "authorized_csv", "--authorization-note",
                "synthetic cli", "--adjustment-basis", "unadjusted",
                "--report", str(report_out),
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(buffer.getvalue())
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["stored"], 750)
        self.assertTrue(report_out.exists())
        self.assertIn("RELIANCE-EQ", json.loads(report_out.read_text(encoding="utf-8"))
                      ["symbols"])

        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            rc = cli_main(["list-imports", "--database", str(self.db_path)])
        self.assertEqual(rc, 0)
        self.assertEqual(len(json.loads(buffer.getvalue())["imports"]), 1)

        backtest_out = self.root / "cli_backtest.json"
        with contextlib.redirect_stdout(io.StringIO()) as buffer:
            rc = cli_main([
                "backtest", "--database", str(self.db_path),
                "--from-date", SESSION_DAYS[0].isoformat(),
                "--to-date", SESSION_DAYS[1].isoformat(),
                "--output", str(backtest_out),
            ])
        self.assertEqual(rc, 0)
        self.assertTrue(backtest_out.exists())
        self.assertEqual(
            set(json.loads(backtest_out.read_text(encoding="utf-8"))
                ["backtest"]["strategies"]),
            {"opening_range", "momentum", "vwap"},
        )


if __name__ == "__main__":
    unittest.main()
