"""Isolated, pre-holdout TejHQ NSE watchlist pilot."""

from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3

from backend.backtesting.window import DEFAULT_HOLDOUT_FROM
from backend.core.market_time import IST, NSE_CALENDAR
from backend.core.paths import ROOT
from backend.market_data.cache import Candle
from backend.market_data.daily_pipeline import DailyPipeline
from backend.market_data.providers.request_budget import ProviderError
from backend.market_data.providers.tejhq_provider import (
    ISIN_PATTERN, MAX_BYTES, normalize_actions, normalize_snapshot,
)
from backend.market_data.staged_scanner import StagedScanner

OWNER_KEY = "tejhq_watchlist_pilot_v1"
SQLITE_APPLICATION_ID = 0x494E5450  # INTP
WATCHLIST_CONFIG = ROOT / "config.paper-full-day-2027-01-01-A-recording-disabled.json"
SESSION_COUNT = 90
HOLDOUT_END = DEFAULT_HOLDOUT_FROM - timedelta(days=1)


def watchlist():
    symbols = json.loads(WATCHLIST_CONFIG.read_text(encoding="utf-8"))["strategy"]["live_symbols"]
    if (len(symbols) != 14 or len(set(symbols)) != 14
            or any(not symbol.endswith("-EQ") for symbol in symbols)):
        raise ProviderError("Could not verify the 14-stock PAPER watchlist.")
    return tuple(symbol.removesuffix("-EQ") for symbol in symbols)


def pilot_sessions(end=None, *, now=None):
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ProviderError("Pilot session calculations require an aware timestamp.")
    today = now.astimezone(IST).date()
    completed = HOLDOUT_END if today > HOLDOUT_END else NSE_CALENDAR.completed_equity_session(now)
    if end is not None and end > completed:
        raise ProviderError("Pilot end enters the holdout or includes an incomplete session.")
    day = end or completed
    sessions = []
    earliest = date(min(NSE_CALENDAR.SUPPORTED_YEARS), 1, 1)
    while day >= earliest and len(sessions) < SESSION_COUNT:
        if NSE_CALENDAR.is_daily_equity_session(day):
            sessions.append(day)
        day -= timedelta(days=1)
    if not sessions:
        raise ProviderError("There are no verified completed sessions in that pilot window.")
    return tuple(reversed(sessions))


class MarketDataPilot:
    def __init__(self, path, *, sessions=None, input_kind=None):
        path = Path(path).resolve()
        if sessions is not None and not path.exists():
            if input_kind not in {"authorized_local", "synthetic"}:
                raise ProviderError("Choose an explicit pilot input kind.")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch(exist_ok=False)
            pipeline = DailyPipeline(path, session_day=NSE_CALENDAR.is_daily_equity_session)
            pipeline.record_metadata(OWNER_KEY, json.dumps({
                "sessions": [day.isoformat() for day in sessions],
                "symbols": watchlist(),
                "input_kind": input_kind,
            }))
            with closing(sqlite3.connect(path)) as conn, conn:
                conn.execute(f"PRAGMA application_id = {SQLITE_APPLICATION_ID}")

        if not path.is_file() or path.stat().st_nlink != 1:
            raise ProviderError("A dedicated pilot database is required.")
        with path.open("rb") as stream:
            header = stream.read(72)
        if (not header.startswith(b"SQLite format 3\x00")
                or int.from_bytes(header[68:72], "big") != SQLITE_APPLICATION_ID):
            raise ProviderError("Database is not a valid watchlist pilot.")
        self.pipeline = DailyPipeline(path, read_only=True,
                                      session_day=NSE_CALENDAR.is_daily_equity_session)
        try:
            owner = json.loads(self.pipeline.metadata(OWNER_KEY) or "null")
            if not isinstance(owner, dict):
                raise ValueError("missing pilot owner")
            self.sessions = tuple(date.fromisoformat(day) for day in owner["sessions"])
            self.symbols = tuple(owner["symbols"])
            self.input_kind = owner["input_kind"]
            if (self.symbols != watchlist()
                    or self.input_kind not in {"authorized_local", "synthetic"}
                    or self.sessions != pilot_sessions(self.sessions[-1])):
                raise ValueError("invalid pilot manifest")
        except (sqlite3.Error, ValueError, KeyError, IndexError, TypeError):
            raise ProviderError("Database is not a valid watchlist pilot.") from None
        if sessions is not None:
            if sessions != self.sessions or input_kind != self.input_kind:
                raise ProviderError("Database belongs to a different pilot window or input kind.")
            self.pipeline = DailyPipeline(path, session_day=NSE_CALENDAR.is_daily_equity_session)

    def import_capture(self, directory, *, captured_on, rights_reference=None):
        """Import a bounded set of local raw response bodies in one transaction."""
        directory = Path(directory)
        if not directory.is_dir():
            raise ProviderError("Provide a local capture directory.")
        if not self.sessions[0] <= captured_on <= datetime.now(IST).date():
            raise ProviderError("Capture date is outside the available historical range.")
        rights_reference = (rights_reference or "").strip()
        if self.input_kind == "authorized_local" and not rights_reference:
            raise ProviderError("A documented NSE access and storage authorization reference is required.")
        if self.input_kind == "synthetic" and rights_reference:
            raise ProviderError("Synthetic and authorized inputs require separate databases.")

        digest = hashlib.sha256()
        digest.update(f"{self.input_kind}:{captured_on}:{rights_reference}\n".encode())

        def payload(relative):
            path = directory / relative
            if not path.is_file():
                return None
            with path.open("rb") as stream:
                data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ProviderError("A local provider response exceeds the file size limit.")
            digest.update(f"{relative.as_posix()}:".encode() + hashlib.sha256(data).digest())
            try:
                decoded = json.loads(data, parse_float=Decimal)
            except (ValueError, UnicodeError):
                raise ProviderError("Invalid JSON in the local provider capture.") from None
            if not isinstance(decoded, dict):
                raise ProviderError("Invalid response envelope in the local provider capture.")
            return decoded

        rows, actions = [], []
        identities = defaultdict(dict)
        start, end = self.sessions[0], self.sessions[-1]
        # Existing observations let later batches supply actions or fill holes.
        for row in self.pipeline.observed_identities(start, end):
            identities[row["symbol"]][date.fromisoformat(row["trade_date"])] = row["isin"]

        snapshot_files = action_files = skipped_actions = 0
        for day in self.sessions:
            snapshot = payload(Path("snapshots") / f"{day}.json")
            if snapshot is None:
                continue
            if day > captured_on:
                raise ProviderError("A snapshot date follows the declared capture date.")
            snapshot_files += 1
            daily_rows = normalize_snapshot(day, snapshot, self.symbols)
            for row in daily_rows:
                previous = identities[row["symbol"]].setdefault(day, row["isin"])
                if previous != row["isin"]:
                    raise ProviderError("Conflicting ISIN for the same ticker and session.")
            rows.extend(daily_rows)

        for symbol in self.symbols:
            action_payload = payload(Path("actions") / f"{symbol}.json")
            if action_payload is None:
                continue
            action_files += 1
            accepted, skipped = normalize_actions(
                symbol, action_payload, start, end, captured_on, identities[symbol])
            skipped_actions += skipped
            actions.extend(accepted)

        if not snapshot_files and not action_files:
            raise ProviderError("No matching snapshots or action responses were found.")
        source = f"tejhq_nse_raw:{self.input_kind}:{digest.hexdigest()}"
        result = self.pipeline.ingest(rows, actions=actions, source=source, as_of=end, strict=True)
        return {
            **result.to_dict(), "snapshot_files": snapshot_files, "action_files": action_files,
            "split_bonus_records_submitted": len(actions), "actions_skipped": skipped_actions,
        }

    def coverage(self, *, start=None, end=None, symbols=None):
        start = start or self.sessions[0]
        end = end or self.sessions[-1]
        symbols = tuple(dict.fromkeys(symbols or self.symbols))
        if (not self.sessions[0] <= start <= end <= self.sessions[-1]
                or not set(symbols).issubset(self.symbols)):
            raise ProviderError("Coverage window or tickers are outside this pilot.")
        expected = [day.isoformat() for day in self.sessions if start <= day <= end]
        observed = defaultdict(set)
        for row in self.pipeline.observed_identities(start, end):
            observed[row["symbol"]].add(row["trade_date"])
        per_token = {}
        for symbol in symbols:
            present = observed[symbol].intersection(expected)
            missing = [day for day in expected if day not in present]
            per_token[symbol] = {
                "sessions_expected": len(expected), "sessions_present": len(present),
                "missing_count": len(missing), "missing_sessions": missing,
                "last_session": max(present, default=None),
                "complete_through_window_end": bool(expected and expected[-1] in present),
            }

        total_present = sum(item["sessions_present"] for item in per_token.values())
        total_expected = len(expected) * len(symbols)
        return {
            "status": "complete" if total_expected and total_present == total_expected else (
                "partial" if total_present else "empty"),
            "mode": "historical_research",
            "input_kind": self.input_kind,
            "current_market_evidence": False,
            "holdout_from": DEFAULT_HOLDOUT_FROM.isoformat(),
            "start_date": start.isoformat(), "end_date": end.isoformat(), "tokens": list(symbols),
            "watchlist_size": len(self.symbols), "sessions_expected": len(expected),
            "coverage": {
                "cells_present": total_present, "cells_expected": total_expected,
                "cells_missing": total_expected - total_present,
                "coverage_percentage": round(100 * total_present / total_expected, 2) if total_expected else None,
                "sampled_instruments": sum(info["sessions_present"] > 0 for info in per_token.values()),
            },
            "per_token": per_token,
        }

    def rank(self, budget_inr, *, as_of=None):
        start, end = self.sessions[0], as_of or self.sessions[-1]
        if end not in self.sessions:
            raise ProviderError("Ranking date must be a completed session inside the historical pilot.")
        budget = Decimal(str(budget_inr))
        if not budget.is_finite() or not 0 < budget <= 10**9:
            raise ProviderError("Enter a research budget between 0 and one billion INR.")
        identities = self.pipeline.observed_identities(start, end)
        latest = {row["symbol"]: row["token"] for row in identities if row["symbol"] in self.symbols}
        instruments = {
            token: {"token": token, "symbol": f"{symbol}-EQ"}
            for symbol, token in latest.items()
            if self.pipeline.identity_as_of(token, end)["symbol"] == symbol
        }

        def daily_provider(token):
            candles = []
            for day, open_, high, low, close, volume in self.pipeline.load_daily(token, start, end):
                session = date.fromisoformat(day)
                stamp = datetime.combine(session, time(), timezone.utc)
                candles.append(Candle(instruments[token]["symbol"], token, stamp, session,
                                      open_, high, low, close, volume))
            return candles

        scanner = StagedScanner(
            {"historical_research_mode": True, "lookback_days": (end - start).days},
            session_day=NSE_CALENDAR.is_daily_equity_session,
            instrument_id_valid=lambda value: ISIN_PATTERN.fullmatch(value) is not None,
        )
        result = scanner.run(instruments, budget_inr=budget, as_of=end, daily_provider=daily_provider)
        # The scanner received dated identities present in this bounded watchlist.
        result["observed_instruments"] = result.pop("master_total")
        result["watchlist_size"] = len(self.symbols)
        result["mode"] = "historical_research"
        result["current_market_evidence"] = False
        return result
