"""Isolated future trading-research interface over news snapshots.

This module is intentionally not connected to PAPER, strategies, execution,
risk limits or orders. It exposes point-in-time decision windows (pre-entry,
during-position and pre-exit) for future research and is validated offline with
synthetic fixtures only. Visibility and correction reconstruction use the same
look-ahead-safe rules as the research interface.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from backend.core.market_time import UTC
from backend.news import SCORE_METHOD
from backend.news.formatting import DISCLOSURES, LOOK_AHEAD_GUARD
from backend.news.research import normalize_symbol, reconstruct_event_at
from backend.news.scoring import (
    aggregate_events_for_symbol,
    compute_scores,
    event_effective_time,
    event_visible_at,
)
from backend.news.text import iso_utc, parse_aware_timestamp

PHASES = ("pre_entry", "during_position", "pre_exit")
DEFAULT_WINDOW_HOURS = {
    "pre_entry": 24.0,
    "during_position": 24.0,
    "pre_exit": 6.0,
}


def validate_windows(
    *,
    pre_entry_hours: float | None = None,
    during_position_hours: float | None = None,
    pre_exit_hours: float | None = None,
) -> dict[str, float]:
    windows = dict(DEFAULT_WINDOW_HOURS)
    for phase, value in (
        ("pre_entry", pre_entry_hours),
        ("during_position", during_position_hours),
        ("pre_exit", pre_exit_hours),
    ):
        if value is None:
            continue
        numeric = float(value)
        if not (0.5 <= numeric <= 720.0):
            raise ValueError(f"{phase}_hours must be between 0.5 and 720.")
        windows[phase] = numeric
    return windows


def analyze_decision_window(
    events: list[dict[str, Any]],
    *,
    symbol: str,
    decision_time: datetime,
    phase: str,
    windows: Mapping[str, float],
    window_hours: float | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    reference = decision_time.astimezone(UTC) if decision_time.tzinfo else decision_time.replace(tzinfo=UTC)
    wanted = normalize_symbol(symbol)
    normalized_phase = str(phase or "pre_entry").strip().lower()
    if normalized_phase not in PHASES:
        raise ValueError(f"phase must be one of: {', '.join(PHASES)}.")
    selected_hours = float(window_hours if window_hours is not None else windows[normalized_phase])
    if not (0.5 <= selected_hours <= 720.0):
        raise ValueError("window_hours must be between 0.5 and 720.")
    window_start = reference - timedelta(hours=selected_hours)
    selected: list[dict[str, Any]] = []
    for event in events:
        if event.get("is_duplicate"):
            continue
        if not event_visible_at(event, reference):
            continue
        effective = event_effective_time(event)
        if effective < window_start or effective > reference:
            continue
        symbols = {
            str(match.get("symbol") or "").upper()
            for match in event.get("matches") or []
            if match.get("symbol")
        }
        if wanted not in symbols:
            continue
        ages = (reference - effective).total_seconds() / 3600.0
        event_matches = event.get("matches") or []
        scores = compute_scores(event, as_of=reference, matches=event_matches)
        symbol_score = next(
            (
                item for item in scores.get("symbols") or []
                if str(item.get("symbol") or "").upper() == wanted
            ),
            None,
        )
        selected.append({
            **{key: value for key, value in event.items() if not key.startswith("_") and key != "future_corrections"},
            "event_age_hours": round(max(0.0, ages), 4),
            "decision_time": iso_utc(reference),
            "decision_scores": scores,
            "decision_symbol_score": symbol_score,
        })
    selected.sort(key=lambda item: (-float(item.get("event_age_hours") or 0.0), str(item.get("event_id") or "")))
    bounded_limit = max(1, min(int(limit), 200))
    aggregate = aggregate_events_for_symbol(
        selected,
        wanted,
        as_of=reference,
        window_hours=selected_hours,
    )
    ages = [float(item["event_age_hours"]) for item in selected]
    events_output = []
    for item in selected[:bounded_limit]:
        scores = item.get("decision_scores") or {}
        event_scores = scores.get("event") or {}
        event_matches = item.get("matches") or []
        match_confidence = max(
            (
                float(match.get("confidence") or 0.0)
                for match in event_matches
                if str(match.get("symbol") or "").upper() == wanted
            ),
            default=0.0,
        )
        events_output.append({
            "event_id": item.get("event_id"),
            "title": item.get("title"),
            "summary": item.get("summary") or "",
            "source_name": item.get("source_name"),
            "url": item.get("url") or None,
            "published_at": item.get("published_at"),
            "first_observed_at": item.get("first_observed_at"),
            "effective_time": iso_utc(event_effective_time(item)),
            "event_age_hours": item["event_age_hours"],
            "category": item.get("category"),
            "sentiment": item.get("sentiment"),
            "sentiment_score": round(float(item.get("sentiment_score") or 0.0), 4),
            "materiality": round(float(item.get("materiality") or 0.0), 4),
            "relevance": round(float(item.get("relevance") or 0.0), 4),
            "match_confidence": round(match_confidence, 4),
            "heuristic_confidence": round(float(item.get("heuristic_confidence") or 0.0), 4),
            "review_required": bool(item.get("review_required")),
            "impact_score": float(event_scores.get("impact_score") or 0.0),
            "signed_score": float(event_scores.get("signed_score") or 0.0),
            "symbol_signed_score": float(
                (item.get("decision_symbol_score") or {}).get("signed_score") or 0.0
            ),
            "symbol_impact_score": float(
                (item.get("decision_symbol_score") or {}).get("impact_score") or 0.0
            ),
            "corrections_applied": int(
                item.get("corrections_applied", item.get("_corrections_applied")) or 0
            ),
            "look_ahead_safe": True,
        })
    return {
        "interface": "isolated_trading_research_v1",
        "phase": normalized_phase,
        "symbol": wanted,
        "decision_time": iso_utc(reference),
        "window_start": iso_utc(window_start),
        "window_hours": selected_hours,
        "windows": {
            "pre_entry_hours": float(windows["pre_entry"]),
            "during_position_hours": float(windows["during_position"]),
            "pre_exit_hours": float(windows["pre_exit"]),
        },
        "look_ahead_safe": True,
        "read_only": True,
        "triggers_provider_requests": False,
        "advisory_context_only": True,
        "connected_to_strategy_or_paper": False,
        "paper_state_accessed": False,
        "strategy_state_accessed": False,
        "fixture_validated": True,
        "event_count": len(selected),
        "events": events_output,
        "events_truncated": len(selected) > len(events_output),
        "decision_context": {
            "event_count": len(selected),
            "oldest_event_age_hours": round(max(ages), 4) if ages else None,
            "newest_event_age_hours": round(min(ages), 4) if ages else None,
            "mean_event_age_hours": round(sum(ages) / len(ages), 4) if ages else None,
            "positive_event_count": aggregate.get("positive_event_count", 0),
            "negative_event_count": aggregate.get("negative_event_count", 0),
            "neutral_event_count": aggregate.get("neutral_event_count", 0),
            "conflict_detected": bool(aggregate.get("conflict_detected")),
            "net_signed_score": aggregate.get("net_signed_score", 0.0),
            "gross_impact_score": aggregate.get("gross_impact_score", 0.0),
            "heuristic_confidence": aggregate.get("heuristic_confidence", 0.0),
            "calibrated_probability": False,
        },
        "aggregate": {
            "symbol": wanted,
            "event_count": aggregate.get("event_count", 0),
            "positive_event_count": aggregate.get("positive_event_count", 0),
            "negative_event_count": aggregate.get("negative_event_count", 0),
            "net_signed_score": aggregate.get("net_signed_score", 0.0),
            "gross_impact_score": aggregate.get("gross_impact_score", 0.0),
            "conflict_detected": bool(aggregate.get("conflict_detected")),
            "heuristic_confidence": aggregate.get("heuristic_confidence", 0.0),
            "calibrated_probability": False,
        },
        "score_method": SCORE_METHOD,
        "guard": LOOK_AHEAD_GUARD,
        "disclosures": list(DISCLOSURES),
        "integration": "research_context_only_not_connected_to_strategy_or_execution",
    }


class TradingResearchService:
    """Read-only decision-window context over the isolated news journal."""

    def __init__(
        self,
        journal,
        *,
        windows: Mapping[str, float] | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.journal = journal
        self.windows = validate_windows(
            pre_entry_hours=(windows or {}).get("pre_entry"),
            during_position_hours=(windows or {}).get("during_position"),
            pre_exit_hours=(windows or {}).get("pre_exit"),
        )
        self._now = now_fn or (lambda: datetime.now(UTC))

    def decision_context(
        self,
        symbol: str,
        *,
        decision_time: str | datetime,
        phase: str = "pre_entry",
        window_hours: float | None = None,
        pre_entry_hours: float | None = None,
        during_position_hours: float | None = None,
        pre_exit_hours: float | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        if isinstance(decision_time, str):
            reference = parse_aware_timestamp(decision_time, field_name="decision_time")
        elif isinstance(decision_time, datetime):
            reference = (
                decision_time.astimezone(UTC)
                if decision_time.tzinfo
                else decision_time.replace(tzinfo=UTC)
            )
        else:
            raise ValueError("decision_time must be an ISO-8601 timestamp with a UTC offset.")
        windows = self.windows
        if any(value is not None for value in (pre_entry_hours, during_position_hours, pre_exit_hours)):
            windows = validate_windows(
                pre_entry_hours=pre_entry_hours if pre_entry_hours is not None else windows["pre_entry"],
                during_position_hours=(
                    during_position_hours
                    if during_position_hours is not None
                    else windows["during_position"]
                ),
                pre_exit_hours=pre_exit_hours if pre_exit_hours is not None else windows["pre_exit"],
            )
        as_of_iso = iso_utc(reference)
        candidates = self.journal.research_events(as_of=as_of_iso, include_duplicates=False)
        reconstructed: list[dict[str, Any]] = []
        for raw_event in candidates:
            event, applied = reconstruct_event_at(raw_event, as_of_iso)
            event["_corrections_applied"] = applied
            reconstructed.append(event)
        result = analyze_decision_window(
            reconstructed,
            symbol=symbol,
            decision_time=reference,
            phase=phase,
            windows=windows,
            window_hours=window_hours,
            limit=limit,
        )
        result["generated_at"] = iso_utc(
            self._now().astimezone(UTC) if self._now().tzinfo else self._now().replace(tzinfo=UTC)
        )
        return result
