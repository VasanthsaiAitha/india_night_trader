"""Per-file quality accumulation and per-symbol report generation."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Iterable, Optional

from backend.core.market_time import NSE_CALENDAR
from backend.market_data.datasets.models import (
    DatasetDescriptor,
    DatasetFilters,
    InstrumentSpec,
    NormalizationError,
    NormalizedBar,
)
from backend.market_data.datasets.normalize import MINUTES_PER_SESSION
from backend.market_data.cache import HOLDOUT_FROM

MAX_EXAMPLES = 50

COUNTER_KEYS = (
    "stored",
    "updated",
    "idempotent_existing",
    "duplicate_timestamps",
    "conflicting_duplicates",
    "revisions",
    "revisions_applied",
    "revisions_rejected",
    "cross_source_conflicts",
    "invalid_ohlc",
    "invalid_price",
    "invalid_price_unit",
    "invalid_timestamp",
    "future_timestamp",
    "negative_volume",
    "missing_volume",
    "invalid_volume",
    "invalid_identity",
    "invalid_adjustment_factor",
    "invalid_adjustment_basis",
    "outside_regular_session",
    "duplicate_same_file",
    "zero_volume",
    "volume_unavailable_candles",
)


def _empty_counters() -> dict[str, int]:
    return {key: 0 for key in COUNTER_KEYS}


@dataclass
class SessionQuality:
    minute_bits: int = 0
    daily_seen: bool = False
    counters: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "minute_bits_hex": format(self.minute_bits, "x") if self.minute_bits else "0",
            "daily_seen": self.daily_seen,
            "counters": dict(self.counters),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionQuality":
        return cls(
            minute_bits=int(data.get("minute_bits_hex", "0"), 16),
            daily_seen=bool(data.get("daily_seen", False)),
            counters=dict(data.get("counters", {})),
        )

    def merge(self, other: "SessionQuality") -> None:
        self.minute_bits |= other.minute_bits
        self.daily_seen = self.daily_seen or other.daily_seen
        for key, value in other.counters.items():
            self.counters[key] = self.counters.get(key, 0) + int(value)


@dataclass
class SymbolFileQuality:
    token: str
    source_symbol: str
    instrument_type: str
    isins: set[str] = field(default_factory=set)
    series: set[str] = field(default_factory=set)
    source_files: set[str] = field(default_factory=set)
    counters: dict[str, int] = field(default_factory=lambda: {k: 0 for k in COUNTER_KEYS})
    sessions: dict[str, SessionQuality] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "token": self.token,
            "source_symbol": self.source_symbol,
            "instrument_type": self.instrument_type,
            "isins": sorted(self.isins),
            "series": sorted(self.series),
            "source_files": sorted(self.source_files),
            "counters": dict(self.counters),
            "sessions": {day: state.to_dict() for day, state in sorted(self.sessions.items())},
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SymbolFileQuality":
        item = cls(
            token=str(data.get("token", "")),
            source_symbol=str(data.get("source_symbol", "")),
            instrument_type=str(data.get("instrument_type", "equity")),
            isins=set(data.get("isins", [])),
            series=set(data.get("series", [])),
            source_files=set(data.get("source_files", [])),
            counters={k: 0 for k in COUNTER_KEYS},
        )
        for key, value in data.get("counters", {}).items():
            item.counters[key] = int(value)
        item.sessions = {
            day: SessionQuality.from_dict(state)
            for day, state in data.get("sessions", {}).items()
        }
        return item

    def merge(self, other: "SymbolFileQuality") -> None:
        self.isins |= other.isins
        self.series |= other.series
        self.source_files |= other.source_files
        for key, value in other.counters.items():
            self.counters[key] = self.counters.get(key, 0) + int(value)
        for day, state in other.sessions.items():
            target = self.sessions.setdefault(day, SessionQuality())
            target.merge(state)


@dataclass
class FileQuality:
    """Quality state for one source file (persisted on completion)."""

    rows_read: int = 0
    counters: dict[str, int] = field(default_factory=lambda: {k: 0 for k in COUNTER_KEYS})
    global_counters: dict[str, int] = field(default_factory=dict)
    symbols: dict[str, SymbolFileQuality] = field(default_factory=dict)
    examples: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rows_read": self.rows_read,
            "counters": dict(self.counters),
            "global_counters": dict(self.global_counters),
            "symbols": {name: item.to_dict() for name, item in sorted(self.symbols.items())},
            "examples": list(self.examples),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FileQuality":
        item = cls(
            rows_read=int(data.get("rows_read", 0)),
            counters={k: 0 for k in COUNTER_KEYS},
            global_counters=dict(data.get("global_counters", {})),
            examples=list(data.get("examples", [])),
        )
        for key, value in data.get("counters", {}).items():
            item.counters[key] = int(value)
        item.symbols = {
            name: SymbolFileQuality.from_dict(state)
            for name, state in data.get("symbols", {}).items()
        }
        return item

    def merge(self, other: "FileQuality") -> None:
        self.rows_read += other.rows_read
        for key, value in other.counters.items():
            self.counters[key] = self.counters.get(key, 0) + int(value)
        for key, value in other.global_counters.items():
            self.global_counters[key] = self.global_counters.get(key, 0) + int(value)
        for name, item in other.symbols.items():
            target = self.symbols.get(name)
            if target is None:
                self.symbols[name] = SymbolFileQuality.from_dict(item.to_dict())
            else:
                target.merge(item)
        if len(self.examples) < MAX_EXAMPLES:
            self.examples.extend(other.examples[: MAX_EXAMPLES - len(self.examples)])

    def _example(self, symbol: Optional[str], kind: str, detail: str,
                 session_date: Optional[date] = None) -> None:
        if len(self.examples) < MAX_EXAMPLES:
            self.examples.append({
                "symbol": symbol,
                "kind": kind,
                "session": session_date.isoformat() if session_date else None,
                "detail": detail[:300],
            })

    def note_global(self, kind: str, symbol: Optional[str] = None, detail: str = "",
                    session_date: Optional[date] = None) -> None:
        self.global_counters[kind] = self.global_counters.get(kind, 0) + 1
        self._example(symbol, kind, detail, session_date)

    def ensure_symbol(self, spec: InstrumentSpec) -> SymbolFileQuality:
        state = self.symbols.get(spec.symbol)
        if state is None:
            state = SymbolFileQuality(
                token=spec.token,
                source_symbol=spec.source_symbol,
                instrument_type=spec.instrument_type,
            )
            self.symbols[spec.symbol] = state
        return state

    def record_issue(self, symbol: str, kind: str, *, session_date: Optional[date] = None,
                     detail: str = "") -> None:
        self.counters[kind] = self.counters.get(kind, 0) + 1
        state = self.symbols.get(symbol)
        if state is not None:
            state.counters[kind] = state.counters.get(kind, 0) + 1
            if session_date is not None:
                session = state.sessions.setdefault(session_date.isoformat(), SessionQuality())
                session.counters[kind] = session.counters.get(kind, 0) + 1
        self._example(symbol, kind, detail, session_date)

    def record_symbol_counter(self, symbol: str, kind: str, amount: int = 1) -> None:
        self.counters[kind] = self.counters.get(kind, 0) + amount
        state = self.symbols.get(symbol)
        if state is not None:
            state.counters[kind] = state.counters.get(kind, 0) + amount

    def session_state(self, symbol: str, session_date: date) -> SessionQuality:
        state = self.symbols[symbol]
        return state.sessions.setdefault(session_date.isoformat(), SessionQuality())

    def is_seen(self, symbol: str, session_date: date, intraday: bool, slot: int) -> bool:
        state = self.symbols.get(symbol)
        if state is None:
            return False
        session = state.sessions.get(session_date.isoformat())
        if session is None:
            return False
        if intraday:
            return bool(session.minute_bits & (1 << slot))
        return session.daily_seen

    def mark_seen(self, bar: NormalizedBar, slot: int, source_file: str) -> None:
        """Mark a candle slot/session as present without counting anomalies."""
        state = self.symbols[bar.candle.symbol]
        if bar.isin:
            state.isins.add(bar.isin)
        if bar.series:
            state.series.add(bar.series)
        if source_file:
            state.source_files.add(source_file)
        session = state.sessions.setdefault(bar.session_date.isoformat(), SessionQuality())
        if bar.intraday:
            session.minute_bits |= (1 << slot)
        else:
            session.daily_seen = True

    def accept(self, bar: NormalizedBar, slot: int, source_file: str) -> None:
        self.mark_seen(bar, slot, source_file)
        if bar.candle.volume == 0 and not bar.volume_unavailable:
            self.record_issue(bar.candle.symbol, "zero_volume",
                              session_date=bar.session_date, detail="zero-volume candle")
        if bar.volume_unavailable:
            self.record_issue(bar.candle.symbol, "volume_unavailable_candles",
                              session_date=bar.session_date,
                              detail="volume unavailable (index) treated as 0")

    def record_invalid(self, symbol: str, error: NormalizationError,
                       spec_source_symbol: str) -> None:
        kind = error.kind
        if kind == "holdout_excluded":
            self.note_global("holdout_excluded", symbol, str(error), error.session_date)
            return
        self.record_issue(symbol, kind, session_date=error.session_date, detail=str(error))


def parse_file_qualities(rows: Iterable[dict[str, Any]]) -> FileQuality:
    merged = FileQuality()
    for row in rows:
        raw = row.get("quality_json") if isinstance(row, dict) else row["quality_json"]
        if not raw:
            continue
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError:
                continue
        if isinstance(raw, dict):
            merged.merge(FileQuality.from_dict(raw))
    return merged


def _expected_session_days(start: date, end: date, exchange: str) -> list[date]:
    days = []
    current = start
    while current <= end:
        if exchange.upper() == "NSE":
            try:
                expected = NSE_CALENDAR.is_historical_trading_day(current)
            except ValueError:
                expected = current.weekday() < 5
        else:
            # Only the NSE calendar is verified in this repository; for other
            # exchanges use weekday convention and report the limitation.
            expected = current.weekday() < 5
        if expected:
            days.append(current)
        current += timedelta(days=1)
    return days


def build_per_symbol_report(
    merged: FileQuality,
    *,
    descriptor: DatasetDescriptor,
    filters: DatasetFilters,
    specs: dict[str, InstrumentSpec],
    import_id: str,
    corporate_actions: Optional[dict[str, Any]] = None,
) -> dict[str, dict[str, Any]]:
    """Build per-symbol quality, replay eligibility and provenance reports."""
    by_canonical_source = {spec.symbol: spec.source_symbol for spec in specs.values()}
    actions = corporate_actions or {}
    actions_by_symbol = actions.get("by_symbol", {}) if isinstance(actions, dict) else {}
    report: dict[str, dict[str, Any]] = {}
    intraday = descriptor.bar_interval == "1m"
    expected_per_session = MINUTES_PER_SESSION if intraday else 1

    for symbol, state in sorted(merged.symbols.items()):
        session_dates = sorted(date.fromisoformat(day) for day in state.sessions)
        first = session_dates[0] if session_dates else None
        last = session_dates[-1] if session_dates else None
        start = filters.from_date or first
        end = filters.to_date or last
        if end is not None and end >= HOLDOUT_FROM:
            end = HOLDOUT_FROM - timedelta(days=1)
        if start is not None and start >= HOLDOUT_FROM:
            start = end
        expected_dates = (
            _expected_session_days(start, end, descriptor.exchange)
            if start and end and start <= end else []
        )
        observed_set = {day.isoformat() for day in session_dates}

        sessions = []
        total_missing_minutes = 0
        total_actual = 0
        for day in session_dates:
            key = day.isoformat()
            session = state.sessions[key]
            if intraday:
                actual = session.minute_bits.bit_count()
                missing = max(0, expected_per_session - actual)
            else:
                actual = 1 if session.daily_seen else 0
                missing = 0
            total_actual += actual
            total_missing_minutes += missing
            counters = dict(session.counters)
            sessions.append({
                "date": key,
                "expected_candles": expected_per_session,
                "actual_candles": actual,
                "missing_minutes": missing,
                "duplicate_timestamps": counters.get("duplicate_timestamps", 0),
                "conflicting_duplicates": counters.get("conflicting_duplicates", 0),
                "invalid_ohlc": counters.get("invalid_ohlc", 0),
                "invalid_price": counters.get("invalid_price", 0),
                "invalid_timestamp": counters.get("invalid_timestamp", 0),
                "negative_volume": counters.get("negative_volume", 0),
                "missing_volume": counters.get("missing_volume", 0),
                "outside_regular_session": counters.get("outside_regular_session", 0),
                "zero_volume": counters.get("zero_volume", 0),
                "volume_unavailable_candles": counters.get("volume_unavailable_candles", 0),
            })

        expected_session_list = [day.isoformat() for day in expected_dates]
        missing_sessions = [day for day in expected_session_list if day not in observed_set]
        counters = dict(state.counters)
        conflict = counters.get("conflicting_duplicates", 0)
        negative = counters.get("negative_volume", 0)
        missing_volume = counters.get("missing_volume", 0) + counters.get("invalid_volume", 0)
        invalid_ohlc = counters.get("invalid_ohlc", 0)
        invalid_price = counters.get("invalid_price", 0)
        invalid_adjustment = counters.get("invalid_adjustment_factor", 0) + counters.get(
            "invalid_adjustment_basis", 0
        )
        invalid_timestamp = counters.get("invalid_timestamp", 0) + counters.get(
            "future_timestamp", 0
        )
        outside = counters.get("outside_regular_session", 0)
        duplicates = counters.get("duplicate_timestamps", 0)
        volume_unavailable = counters.get("volume_unavailable_candles", 0)
        revisions = counters.get("revisions", 0)
        revisions_rejected = counters.get("revisions_rejected", 0)
        cross_source_conflicts = counters.get("cross_source_conflicts", 0)

        reasons: list[str] = []
        if not intraday:
            eligibility = "ineligible"
            reasons.append("daily bars are not intraday replay inputs")
        elif total_actual == 0:
            eligibility = "ineligible"
            reasons.append("no accepted candles")
        elif conflict:
            eligibility = "ineligible"
            reasons.append(f"{conflict} conflicting duplicate timestamps")
        else:
            if missing_sessions:
                reasons.append(f"{len(missing_sessions)} missing expected sessions")
            if total_missing_minutes:
                reasons.append(f"{total_missing_minutes} missing regular-session minutes")
            if duplicates:
                reasons.append(f"{duplicates} duplicate timestamps")
            if invalid_ohlc:
                reasons.append(f"{invalid_ohlc} invalid OHLC rows rejected")
            if invalid_price:
                reasons.append(f"{invalid_price} invalid price rows rejected")
            if invalid_adjustment:
                reasons.append(
                    f"{invalid_adjustment} invalid adjustment/corporate-action rows rejected"
                )
            if invalid_timestamp:
                reasons.append(f"{invalid_timestamp} invalid timestamps rejected")
            if negative:
                reasons.append(f"{negative} negative-volume rows rejected")
            if missing_volume:
                reasons.append(f"{missing_volume} missing/invalid volume rows rejected")
            if outside:
                reasons.append(f"{outside} rows outside regular sessions rejected")
            if volume_unavailable:
                reasons.append(f"{volume_unavailable} candles with unavailable volume")
            if revisions or revisions_rejected:
                reasons.append(f"{revisions} historical revisions observed")
            if cross_source_conflicts:
                reasons.append(f"{cross_source_conflicts} cross-source conflicts")
            eligibility = "exact" if not reasons else "approximate"

        source_symbol = state.source_symbol or by_canonical_source.get(symbol, "")
        action = actions_by_symbol.get(source_symbol, actions_by_symbol.get(symbol))
        report[symbol] = {
            "symbol": symbol,
            "token": state.token,
            "source_symbol": source_symbol,
            "instrument_type": state.instrument_type,
            "available_sessions": [day.isoformat() for day in session_dates],
            "session_count": len(session_dates),
            "expected_session_count": len(expected_session_list),
            "missing_sessions": missing_sessions,
            "expected_candles_per_session": expected_per_session,
            "expected_candles": len(expected_session_list) * expected_per_session,
            "actual_candles": total_actual,
            "missing_minutes": total_missing_minutes if intraday else 0,
            "sessions": sessions,
            "duplicate_timestamps": duplicates,
            "conflicting_duplicates": conflict,
            "invalid_ohlc": invalid_ohlc,
            "invalid_price": invalid_price,
            "invalid_adjustment": invalid_adjustment,
            "invalid_timestamp": invalid_timestamp,
            "negative_volume": negative,
            "missing_volume": missing_volume,
            "volume_anomalies": negative + missing_volume,
            "zero_volume": counters.get("zero_volume", 0),
            "volume_unavailable_candles": volume_unavailable,
            "outside_regular_session": outside,
            "historical_revisions": revisions,
            "revisions_applied": counters.get("revisions_applied", 0),
            "revisions_rejected": revisions_rejected,
            "cross_source_conflicts": cross_source_conflicts,
            "idempotent_existing_rows": counters.get("idempotent_existing", 0),
            "isins": sorted(state.isins),
            "series": sorted(state.series),
            "corporate_action_adjustment_status": {
                "basis": descriptor.adjustment_basis,
                "notes": descriptor.corporate_action_notes,
                "details": action,
            },
            "replay_eligibility": eligibility,
            "exact_replay": eligibility == "exact",
            "approximate_replay": eligibility in {"exact", "approximate"},
            "replay_reasons": reasons,
            "source_provenance": {
                "provider_id": descriptor.provider_id,
                "dataset_id": descriptor.dataset_id,
                "source_label": descriptor.source_label,
                "source_url": descriptor.source_url,
                "license_name": descriptor.license_name,
                "license_url": descriptor.license_url,
                "permission_status": descriptor.permission_status,
                "permission_flags": dict(descriptor.extra.get("permission_flags", {})),
                "adjustment_basis": descriptor.adjustment_basis,
                "timestamp_convention": descriptor.timestamp_convention,
                "holdout_from": HOLDOUT_FROM.isoformat(),
                "import_id": import_id,
                "source_files": sorted(state.source_files),
            },
        }
    return report


def summarize_quality(merged: FileQuality) -> dict[str, Any]:
    counters = dict(merged.counters)
    counters.update({
        "rows_read": merged.rows_read,
        "unmapped_symbol": merged.global_counters.get("unmapped_symbol", 0),
        "invalid_identity": counters.get("invalid_identity", 0)
        + merged.global_counters.get("invalid_identity", 0),
        "holdout_excluded": merged.global_counters.get("holdout_excluded", 0),
        "filtered_out_date": merged.global_counters.get("filtered_out_date", 0),
        "unmapped_symbol_rows": merged.global_counters.get("unmapped_symbol", 0),
    })
    counters["volume_anomalies"] = (
        counters.get("negative_volume", 0)
        + counters.get("missing_volume", 0)
        + counters.get("invalid_volume", 0)
    )
    return counters
