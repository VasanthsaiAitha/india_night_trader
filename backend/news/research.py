"""Look-ahead-safe point-in-time news research interface.

Research reads are read-only, never trigger provider network requests, and are
not connected to strategy signals, backtests or execution. Visibility requires
both publication time and first-observation time to be at or before ``as_of``.
Corrections observed after ``as_of`` are reverted using stored before
snapshots, and stored symbol matches are used without applying a later
instrument universe or later quotes.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Any, Mapping

from backend.core.market_time import UTC
from backend.news import SCORE_METHOD
from backend.news.classification import CATEGORIES
from backend.news.formatting import DISCLOSURES, LOOK_AHEAD_GUARD, format_event
from backend.news.matching import is_known_symbol
from backend.news.scoring import (
    CONFLICT_WINDOW_HOURS,
    DISCLAIMER,
    aggregate_events_for_symbol,
    event_effective_time,
    event_visible_at,
)
from backend.news.text import iso_utc, parse_aware_timestamp, parse_stored_utc
from backend.persistence.news_journal import SNAPSHOT_FIELDS, NewsJournal

_SYMBOL_RE = re.compile(r"^[A-Z0-9&\-]{1,20}$")


def normalize_symbol(value: str) -> str:
    """Normalize watchlist/ticker notation (for example ``RELIANCE-EQ``)."""
    text = str(value or "").strip().upper()
    if text.endswith("-EQ"):
        text = text[:-3]
    if text.endswith(".NS") or text.endswith(".BO"):
        text = text[:-3]
    if not text or not _SYMBOL_RE.match(text):
        raise ValueError("symbol must be a valid NSE symbol such as RELIANCE or ITC.")
    return text


def reconstruct_event_at(event: Mapping[str, Any], as_of: str) -> tuple[dict[str, Any], int]:
    """Revert corrections observed after ``as_of`` to their before snapshot."""
    reconstructed = dict(event)
    reconstructed["matches"] = list(event.get("matches") or [])
    future = list(event.get("future_corrections") or [])
    applied = 0
    for correction in reversed(future):
        observed_at = str(correction.get("observed_at") or "")
        if not observed_at or observed_at <= as_of:
            continue
        changes = correction.get("changes")
        if not isinstance(changes, Mapping):
            continue
        before = changes.get("before")
        if not isinstance(before, Mapping):
            continue
        for field in SNAPSHOT_FIELDS:
            if field in before:
                if field == "matches":
                    reconstructed["matches"] = [dict(item) for item in (before.get("matches") or [])]
                elif field in ("sectors", "classification", "score", "explanations", "ai"):
                    value = before.get(field)
                    reconstructed[field] = value.copy() if isinstance(value, Mapping) else (
                        list(value) if isinstance(value, list) else value
                    )
                else:
                    reconstructed[field] = before.get(field)
        applied += 1
    reconstructed.pop("future_corrections", None)
    reconstructed["corrections_applied"] = applied
    return reconstructed, applied


def _visible_and_filtered(
    journal: NewsJournal,
    *,
    as_of: str,
    reference: datetime,
    symbol: str | None = None,
    category: str | None = None,
    horizon_start: datetime | None = None,
    include_duplicates: bool = False,
) -> list[dict[str, Any]]:
    candidates = journal.research_events(as_of=as_of, include_duplicates=include_duplicates)
    selected: list[dict[str, Any]] = []
    for raw_event in candidates:
        event, applied = reconstruct_event_at(raw_event, as_of)
        if not include_duplicates and event.get("is_duplicate"):
            continue
        if not event_visible_at(event, reference):
            continue
        effective = event_effective_time(event)
        if horizon_start is not None and effective < horizon_start:
            continue
        if symbol:
            symbols = {str(match.get("symbol") or "").upper() for match in event.get("matches") or []}
            if symbol not in symbols:
                continue
        if category and event.get("category") != category:
            continue
        event["_corrections_applied"] = applied
        event["_effective_dt"] = effective
        selected.append(event)
    selected.sort(key=lambda item: (-item["_effective_dt"].timestamp(), str(item.get("event_id") or "")))
    return selected


def _strip_internal(event: dict[str, Any]) -> dict[str, Any]:
    clean = dict(event)
    for key in ("_corrections_applied", "_effective_dt"):
        clean.pop(key, None)
    return clean


class ResearchService:
    """Read-only point-in-time queries over stored news events."""

    def __init__(self, journal: NewsJournal) -> None:
        self.journal = journal

    def events(
        self,
        *,
        as_of: str,
        symbol: str | None = None,
        category: str | None = None,
        horizon_hours: float | None = None,
        include_duplicates: bool = False,
        limit: int = 100,
    ) -> dict[str, Any]:
        reference = parse_aware_timestamp(as_of, field_name="as_of")
        as_of_iso = iso_utc(reference)
        normalized_symbol = normalize_symbol(symbol) if symbol is not None and str(symbol).strip() else None
        normalized_category = None
        if category is not None and str(category).strip():
            normalized_category = str(category).strip().lower()
            if normalized_category not in CATEGORIES:
                raise ValueError(f"category must be one of: {', '.join(CATEGORIES)}.")
        horizon_start = None
        horizon_value = None
        if horizon_hours is not None:
            horizon_value = float(horizon_hours)
            if not (0.0 < horizon_value <= 24.0 * 365.0):
                raise ValueError("horizon_hours must be greater than 0 and at most 8760.")
            horizon_start = reference - timedelta(hours=horizon_value)
        bounded_limit = max(1, min(int(limit), 500))
        selected = _visible_and_filtered(
            self.journal,
            as_of=as_of_iso,
            reference=reference,
            symbol=normalized_symbol,
            category=normalized_category,
            horizon_start=horizon_start,
            include_duplicates=include_duplicates,
        )
        counts_by_symbol: dict[str, int] = {}
        for event in selected:
            for symbol_item in sorted({str(match.get("symbol") or "") for match in event.get("matches") or []}):
                if symbol_item:
                    counts_by_symbol[symbol_item] = counts_by_symbol.get(symbol_item, 0) + 1
        limited = selected[:bounded_limit]
        events = [
            format_event(
                _strip_internal(event),
                as_of=reference,
                matches=event.get("matches") or [],
                research=True,
                corrections_applied=int(event.get("_corrections_applied") or 0),
            )
            for event in limited
        ]
        return {
            "as_of": as_of_iso,
            "look_ahead_safe": True,
            "read_only": True,
            "triggers_provider_requests": False,
            "guard": LOOK_AHEAD_GUARD,
            "filters": {
                "symbol": normalized_symbol,
                "category": normalized_category,
                "horizon_hours": horizon_value,
                "include_duplicates": bool(include_duplicates),
                "limit": bounded_limit,
            },
            "count": len(events),
            "total_matching": len(selected),
            "counts_by_symbol": dict(sorted(counts_by_symbol.items())),
            "events": events,
            "score_method": SCORE_METHOD,
            "calibrated_probability": False,
            "disclosure": DISCLAIMER,
            "disclosures": list(DISCLOSURES),
            "integration": "research_context_only_not_connected_to_strategy_or_execution",
        }

    def symbol_summary(
        self,
        symbol: str,
        *,
        as_of: str,
        window_hours: float = CONFLICT_WINDOW_HOURS,
        event_limit: int = 200,
    ) -> dict[str, Any]:
        reference = parse_aware_timestamp(as_of, field_name="as_of")
        as_of_iso = iso_utc(reference)
        wanted = normalize_symbol(symbol)
        window = float(window_hours)
        if not (1.0 <= window <= 720.0):
            raise ValueError("window_hours must be between 1 and 720.")
        horizon_start = reference - timedelta(hours=window)
        selected = _visible_and_filtered(
            self.journal,
            as_of=as_of_iso,
            reference=reference,
            symbol=wanted,
            horizon_start=horizon_start,
            include_duplicates=False,
        )
        aggregate = aggregate_events_for_symbol(
            [_strip_internal(event) for event in selected],
            wanted,
            as_of=reference,
            window_hours=window,
        )
        bounded_limit = max(1, min(int(event_limit), 500))
        events = [
            format_event(
                _strip_internal(event),
                as_of=reference,
                matches=event.get("matches") or [],
                research=True,
                corrections_applied=int(event.get("_corrections_applied") or 0),
            )
            for event in selected[:bounded_limit]
        ]
        return {
            **aggregate,
            "symbol": wanted,
            "known_symbol": is_known_symbol(wanted),
            "as_of": as_of_iso,
            "look_ahead_safe": True,
            "read_only": True,
            "triggers_provider_requests": False,
            "guard": LOOK_AHEAD_GUARD,
            "duplicates_excluded": True,
            "events": events,
            "event_count": aggregate["event_count"],
            "score_method": SCORE_METHOD,
            "integration": "research_context_only_not_connected_to_strategy_or_execution",
            "disclosures": list(DISCLOSURES),
        }
