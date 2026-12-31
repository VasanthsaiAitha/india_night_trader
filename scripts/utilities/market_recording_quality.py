"""Offline recorder audit and authorized one-minute CSV dataset import."""

import argparse
import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import datetime, time, timedelta, timezone
from pathlib import Path

from backend.core.market_time import IST, NSE_CALENDAR
from backend.market_data.cache import HOLDOUT_FROM, HistoricalCache, _normalize_candle, _valid_ohlc


def audit(path):
    uri = Path(path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        runs = []
        for record in db.execute("SELECT * FROM recorder_runs ORDER BY rowid"):
            rows = db.execute(
                "SELECT * FROM market_data_observations WHERE run_id=? ORDER BY sequence",
                (record["run_id"],),
            ).fetchall()
            counts = Counter(row["event_type"] for row in rows)
            missing = record["attempted"] - len(rows)
            instants = [datetime.fromisoformat(row["observed_at"]) for row in rows]
            regressions = sum(b < a for a, b in zip(instants, instants[1:]))
            minutes = defaultdict(set)
            repeated = 0
            for row in rows:
                if row["event_type"] == "candle":
                    marks = minutes[row["symbol"]]
                    repeated += row["exchange_timestamp"] in marks
                    marks.add(row["exchange_timestamp"])
            gaps = sum(
                max(0, int((b - a).total_seconds() // 60) - 1)
                for marks in minutes.values()
                for stamps in [sorted(datetime.fromisoformat(mark) for mark in marks)]
                for a, b in zip(stamps, stamps[1:])
                if a.astimezone(IST).date() == b.astimezone(IST).date()
            )
            complete = bool(record["sealed"] and not missing and not record["invalid"]
                            and not regressions and counts["lifecycle"] >= 2
                            and rows[-1]["exit_reason"] == "complete")
            runs.append(dict(record) | {
                "event_counts": dict(counts), "missing_sequences": missing,
                "symbols": sorted({row["symbol"] for row in rows if row["symbol"]}),
                "clock_regressions": regressions, "within_observed_range_missing_minutes": gaps,
                "repeated_candle_observations": repeated, "complete_capture": complete,
                "exact_replay": False, "approximate_replay": bool(complete and counts["quote"]),
            })
        return runs


def import_minutes(source, destination, authorization_note):
    """Build a new research-only cache from a rights-cleared local CSV."""
    if not authorization_note.strip():
        raise ValueError("Provide a source/access and retention authorization note.")
    source, destination = Path(source), Path(destination)
    raw = source.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    groups = defaultdict(dict)
    counts = Counter()
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig")))
    required = {"symbol", "token", "timestamp", "unit", "open", "high", "low", "close", "volume"}
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError("Missing required minute CSV columns.")
    for row in reader:
        symbol, token = row["symbol"], row["token"]
        try:
            instant = datetime.fromisoformat(row["timestamp"])
            if instant.utcoffset() is None or instant.second or instant.microsecond:
                raise ValueError("Expected an aware minute-start timestamp.")
            local = instant.astimezone(IST)
            if row.get("date") and row["date"] != local.date().isoformat():
                raise ValueError("Timestamp/date mismatch.")
        except (TypeError, ValueError):
            counts["timestamp_inconsistencies"] += 1
            continue
        if local.date() >= HOLDOUT_FROM:
            counts["holdout_excluded"] += 1
            continue
        try:
            if not (re.fullmatch(r"[A-Z0-9&-]{1,40}", symbol)
                    and re.fullmatch(r"[0-9]{1,24}", token)
                    and NSE_CALENDAR.is_trading_day(local.date())
                    and time(9, 15) <= local.time() < time(15, 30)):
                raise ValueError("Outside eligible instrument/session scope.")
            row["timestamp"] = instant.astimezone(timezone.utc).isoformat()
            if _valid_ohlc(_normalize_candle(symbol, token, row)):
                raise ValueError("Invalid candle.")
        except (ArithmeticError, TypeError, ValueError):
            counts["invalid"] += 1
            continue
        group = groups[symbol, token, local.date()]
        if row["timestamp"] in group:
            counts["duplicate"] += 1
            if row != group[row["timestamp"]]:
                counts["conflicting_duplicates"] += 1
            continue
        group[row["timestamp"]] = row
    if destination.exists():
        raise FileExistsError(destination)
    coverage = [{
        "symbol": symbol, "token": token, "session": day.isoformat(),
        "observed_minutes": len(rows), "missing_minutes": 375 - len(rows),
    } for (symbol, token, day), rows in sorted(groups.items())]
    report = {
        "dataset_id": f"operator-minute-v1:{digest}",
        "symbols": sorted({item["symbol"] for item in coverage}),
        "sessions": sorted({item["session"] for item in coverage}),
        "coverage": coverage, "issues": dict(counts),
        "exact_replay": False,
        "approximate_replay": bool(coverage and not counts["conflicting_duplicates"]
                                   and all(not item["missing_minutes"] for item in coverage)),
        "holdout_from": HOLDOUT_FROM.isoformat(),
    }
    # Reserve the path exclusively to prevent overwriting an existing dataset.
    with destination.open("xb"):
        pass
    with HistoricalCache(destination) as cache:
        for (symbol, token, _), rows in groups.items():
            cache.store_candles(symbol, token, list(rows.values()), "operator_csv")
        cache.set_data_version(report["dataset_id"], note=json.dumps({
            "authorization": authorization_note, "quality": report,
            "timestamp_convention": "UTC minute start",
        }))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    inspect = sub.add_parser("audit")
    inspect.add_argument("database", type=Path)
    ingest = sub.add_parser("import-minutes")
    ingest.add_argument("csv", type=Path)
    ingest.add_argument("destination", type=Path)
    ingest.add_argument("--authorization-note", required=True)
    args = parser.parse_args()
    result = (audit(args.database) if args.action == "audit" else
              import_minutes(args.csv, args.destination, args.authorization_note))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
