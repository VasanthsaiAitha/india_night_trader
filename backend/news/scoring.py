"""Explainable deterministic news scoring, time decay and conflict handling.

Scores are deterministic heuristics for research prioritization. They are not
validated probabilities, expected returns or trading signals. News scores are
never consumed by strategies, risk controls or order execution.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from backend.core.market_time import UTC
from backend.news import SCORE_METHOD
from backend.news.text import iso_utc, parse_aware_timestamp, parse_stored_utc

RECENCY_HALF_LIFE_HOURS = 24.0
CONFLICT_WINDOW_HOURS = 72.0
CONFLICT_MIN_SENTIMENT = 0.15
CONFLICT_MIN_MATERIALITY = 0.25
CONFLICT_DAMPENING = 0.5
DISCLAIMER = (
    "Deterministic heuristic research score, not a validated probability, expected return, "
    "investment advice or trading signal. News scores never affect PAPER signals or orders."
)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _stored_utc(value) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)
    return parse_stored_utc(value)


def event_effective_time(event: Mapping[str, Any]) -> datetime:
    """Look-ahead-safe effective time: later of publication and first observation."""
    published = _stored_utc(event["published_at"])
    observed = _stored_utc(event["first_observed_at"])
    return max(published, observed)


def event_visible_at(event: Mapping[str, Any], as_of: datetime) -> bool:
    reference = as_of.astimezone(UTC)
    try:
        return (
            _stored_utc(event["published_at"]) <= reference
            and _stored_utc(event["first_observed_at"]) <= reference
        )
    except (KeyError, TypeError, ValueError):
        return False


def recency_decay(
    *,
    as_of: datetime,
    effective_time: datetime,
    half_life_hours: float = RECENCY_HALF_LIFE_HOURS,
) -> tuple[float, float]:
    """Return (decay, age_hours). Decay is 0 before the event is visible."""
    reference = as_of.astimezone(UTC)
    effective = effective_time.astimezone(UTC)
    if reference < effective:
        return 0.0, round((reference - effective).total_seconds() / 3600.0, 3)
    age_hours = (reference - effective).total_seconds() / 3600.0
    half_life = max(0.25, float(half_life_hours))
    decay = 0.5 ** (age_hours / half_life)
    return round(decay, 6), round(age_hours, 3)


def compute_scores(
    event: Mapping[str, Any],
    *,
    as_of: datetime | str,
    matches: Iterable[Mapping[str, Any]] | None = None,
    half_life_hours: float = RECENCY_HALF_LIFE_HOURS,
) -> dict[str, Any]:
    """Compute explainable event and per-symbol heuristic scores at ``as_of``."""
    reference = parse_aware_timestamp(as_of, field_name="as_of") if not isinstance(as_of, datetime) else (
        as_of.astimezone(UTC) if as_of.tzinfo else as_of.replace(tzinfo=UTC)
    )
    effective = event_effective_time(event)
    decay, age_hours = recency_decay(
        as_of=reference, effective_time=effective, half_life_hours=half_life_hours
    )
    visible = event_visible_at(event, reference)
    sentiment_score = _clamp(float(event.get("sentiment_score") or 0.0), -1.0, 1.0)
    materiality = _clamp(float(event.get("materiality") or 0.0), 0.0, 1.0)
    classification_confidence = _clamp(float(event.get("heuristic_confidence") or 0.0), 0.0, 1.0)
    match_list = list(matches if matches is not None else event.get("matches") or [])
    if event.get("relevance") is not None:
        relevance = _clamp(float(event.get("relevance") or 0.0), 0.0, 1.0)
    elif match_list:
        relevance = max(_clamp(float(match.get("confidence") or 0.0), 0.0, 1.0) for match in match_list)
    else:
        relevance = 0.0
    if not match_list:
        # Event-level relevance fallback for sector/market items without a symbol.
        scope = str(event.get("scope") or "market")
        if relevance <= 0.0:
            relevance = 0.50 if scope == "sector" else 0.35 if scope == "market" else 0.0

    event_signed = round(100.0 * sentiment_score * materiality * relevance * decay, 2)
    event_impact = round(abs(event_signed), 2)

    symbol_scores: list[dict[str, Any]] = []
    for match in match_list:
        symbol = str(match.get("symbol") or "").strip().upper()
        if not symbol:
            continue
        relationship = (match.get("explanation") or {}).get("relationship")
        if relationship in {"counterparty", "sector_exposure", "parent_company", "uncertain"}:
            continue
        match_confidence = _clamp(float(match.get("confidence") or 0.0), 0.0, 1.0)
        signed = round(100.0 * sentiment_score * materiality * match_confidence * decay, 2)
        impact = round(abs(signed), 2)
        combined_confidence = round(classification_confidence * match_confidence, 4)
        symbol_scores.append({
            "symbol": symbol,
            "match_type": str(match.get("match_type") or ""),
            "match_confidence": round(match_confidence, 4),
            "matched_text": str(match.get("matched_text") or ""),
            "review_required": bool(match.get("review_required")),
            "signed_score": signed,
            "impact_score": impact,
            "heuristic_confidence": combined_confidence,
            "components": {
                "sentiment_score": sentiment_score,
                "materiality": materiality,
                "match_confidence": round(match_confidence, 4),
                "classification_confidence": classification_confidence,
                "recency_decay": decay,
                "age_hours": age_hours,
            },
        })
    symbol_scores.sort(key=lambda item: (-abs(item["signed_score"]), item["symbol"]))

    return {
        "method": SCORE_METHOD,
        "calibrated_probability": False,
        "heuristic_only": True,
        "as_of": iso_utc(reference),
        "effective_time": iso_utc(effective),
        "visible_at_as_of": visible,
        "age_hours": age_hours,
        "recency_decay": decay,
        "half_life_hours": half_life_hours,
        "event": {
            "signed_score": event_signed,
            "impact_score": event_impact,
            "sentiment_score": round(sentiment_score, 4),
            "materiality": round(materiality, 4),
            "relevance": round(relevance, 4),
            "classification_confidence": round(classification_confidence, 4),
            "visibility": "visible" if visible else "not_yet_visible",
            "conflict": False,
        },
        "symbols": symbol_scores,
        "components": [
            {"name": "sentiment_score", "value": round(sentiment_score, 4), "range": "[-1, 1]"},
            {"name": "materiality", "value": round(materiality, 4), "range": "[0, 1]"},
            {"name": "relevance", "value": round(relevance, 4), "range": "[0, 1]"},
            {"name": "recency_decay", "value": decay, "range": "[0, 1]"},
            {"name": "age_hours", "value": age_hours},
        ],
        "formula": {
            "event_signed_score": "round(100 * sentiment_score * materiality * relevance * recency_decay, 2)",
            "symbol_signed_score": "round(100 * sentiment_score * materiality * match_confidence * recency_decay, 2)",
            "impact_score": "abs(signed_score)",
            "recency_decay": "0.5 ** (age_hours / half_life_hours); 0 before effective_time",
            "effective_time": "max(published_at, first_observed_at)",
            "heuristic_confidence": "classification_confidence * match_confidence (heuristic rule strength, not probability)",
        },
        "disclaimer": DISCLAIMER,
    }


def _match_for_symbol(event: Mapping[str, Any], symbol: str) -> Mapping[str, Any] | None:
    wanted = symbol.upper()
    for match in event.get("matches") or []:
        relationship = (match.get("explanation") or {}).get("relationship")
        if relationship in {"counterparty", "sector_exposure", "parent_company", "uncertain"}:
            continue
        if str(match.get("symbol") or "").upper() == wanted:
            return match
    return None


def _strong_polarity(event: Mapping[str, Any]) -> str | None:
    sentiment_score = float(event.get("sentiment_score") or 0.0)
    materiality = float(event.get("materiality") or 0.0)
    if materiality < CONFLICT_MIN_MATERIALITY:
        return None
    if sentiment_score >= CONFLICT_MIN_SENTIMENT:
        return "positive"
    if sentiment_score <= -CONFLICT_MIN_SENTIMENT:
        return "negative"
    return None


def aggregate_events_for_symbol(
    events: Iterable[Mapping[str, Any]],
    symbol: str,
    *,
    as_of: datetime | str,
    window_hours: float = CONFLICT_WINDOW_HOURS,
    half_life_hours: float = RECENCY_HALF_LIFE_HOURS,
) -> dict[str, Any]:
    """Aggregate primary visible events for one symbol at a point in time."""
    wanted = str(symbol or "").strip().upper()
    reference = parse_aware_timestamp(as_of, field_name="as_of") if not isinstance(as_of, datetime) else (
        as_of.astimezone(UTC) if as_of.tzinfo else as_of.replace(tzinfo=UTC)
    )
    window = max(1.0, float(window_hours))
    window_start = reference - timedelta(hours=window)
    contributions: list[dict[str, Any]] = []
    positive_ids: list[str] = []
    negative_ids: list[str] = []
    categories: dict[str, int] = {}
    total_confidence = 0.0
    seen: set[str] = set()
    for event in events:
        if not isinstance(event, Mapping):
            continue
        event_id = str(event.get("event_id") or "")
        if event_id in seen or event.get("is_duplicate"):
            continue
        match = _match_for_symbol(event, wanted)
        if match is None:
            continue
        if not event_visible_at(event, reference):
            continue
        effective = event_effective_time(event)
        if effective < window_start:
            continue
        seen.add(event_id)
        decay, age_hours = recency_decay(
            as_of=reference, effective_time=effective, half_life_hours=half_life_hours
        )
        sentiment_score = _clamp(float(event.get("sentiment_score") or 0.0), -1.0, 1.0)
        materiality = _clamp(float(event.get("materiality") or 0.0), 0.0, 1.0)
        match_confidence = _clamp(float(match.get("confidence") or 0.0), 0.0, 1.0)
        classification_confidence = _clamp(float(event.get("heuristic_confidence") or 0.0), 0.0, 1.0)
        signed = round(100.0 * sentiment_score * materiality * match_confidence * decay, 2)
        impact = round(abs(signed), 2)
        polarity = _strong_polarity(event)
        if polarity == "positive":
            positive_ids.append(event_id)
        elif polarity == "negative":
            negative_ids.append(event_id)
        category = str(event.get("category") or "general")
        categories[category] = categories.get(category, 0) + 1
        total_confidence += classification_confidence * match_confidence
        contributions.append({
            "event_id": event_id,
            "title": event.get("title"),
            "published_at": event.get("published_at"),
            "first_observed_at": event.get("first_observed_at"),
            "effective_time": iso_utc(effective),
            "source_name": event.get("source_name"),
            "category": category,
            "sentiment": event.get("sentiment"),
            "sentiment_score": round(sentiment_score, 4),
            "materiality": round(materiality, 4),
            "match_confidence": round(match_confidence, 4),
            "recency_decay": decay,
            "age_hours": age_hours,
            "signed_score": signed,
            "impact_score": impact,
            "strong_polarity": polarity,
        })
    contributions.sort(key=lambda item: (-abs(item["signed_score"]), item["event_id"]))
    raw_sum = round(sum(item["signed_score"] for item in contributions), 2)
    gross_impact = round(sum(item["impact_score"] for item in contributions), 2)
    conflict = bool(positive_ids and negative_ids)
    penalty = CONFLICT_DAMPENING if conflict else 1.0
    net_score = round(raw_sum * penalty, 2)
    event_count = len(contributions)
    positive_count = sum(1 for item in contributions if item["sentiment"] == "positive")
    negative_count = sum(1 for item in contributions if item["sentiment"] == "negative")
    neutral_count = sum(1 for item in contributions if item["sentiment"] not in ("positive", "negative"))
    latest_effective = max((item["effective_time"] for item in contributions), default=None)
    return {
        "symbol": wanted,
        "as_of": iso_utc(reference),
        "window_hours": window,
        "half_life_hours": half_life_hours,
        "event_count": event_count,
        "primary_event_count": event_count,
        "duplicate_events_excluded": True,
        "positive_event_count": positive_count,
        "negative_event_count": negative_count,
        "neutral_event_count": neutral_count,
        "raw_signed_score_sum": raw_sum,
        "conflict_detected": conflict,
        "conflict_penalty_factor": penalty,
        "net_signed_score": net_score,
        "gross_impact_score": gross_impact,
        "positive_strong_event_ids": sorted(positive_ids),
        "negative_strong_event_ids": sorted(negative_ids),
        "conflicting_event_ids": sorted(positive_ids + negative_ids) if conflict else [],
        "latest_event_at": latest_effective,
        "categories": dict(sorted(categories.items())),
        "heuristic_confidence": round(total_confidence / event_count, 4) if event_count else 0.0,
        "calibrated_probability": False,
        "heuristic_only": True,
        "contributions": contributions,
        "explanation": {
            "formula": "net_signed_score = (sum of decayed per-symbol signed scores of primary visible events in window) * conflict_penalty_factor",
            "conflict_rule": (
                "conflict_detected when at least one strong positive and one strong negative event "
                f"(sentiment_score >= {CONFLICT_MIN_SENTIMENT} or <= -{CONFLICT_MIN_SENTIMENT}, "
                f"materiality >= {CONFLICT_MIN_MATERIALITY}) coexist in the window; "
                f"net score is dampened by {CONFLICT_DAMPENING}."
            ),
            "heuristic_confidence_note": "Mean classification * match heuristic strength, not a probability.",
            "disclaimer": DISCLAIMER,
        },
        "disclaimer": DISCLAIMER,
    }


def aggregate_market(
    events: Iterable[Mapping[str, Any]],
    *,
    as_of: datetime | str,
    window_hours: float = CONFLICT_WINDOW_HOURS,
    half_life_hours: float = RECENCY_HALF_LIFE_HOURS,
) -> dict[str, Any]:
    """Aggregate primary visible events across the market at a point in time."""
    reference = parse_aware_timestamp(as_of, field_name="as_of") if not isinstance(as_of, datetime) else (
        as_of.astimezone(UTC) if as_of.tzinfo else as_of.replace(tzinfo=UTC)
    )
    window = max(1.0, float(window_hours))
    window_start = reference - timedelta(hours=window)
    by_category: dict[str, int] = {}
    by_sentiment: dict[str, int] = {}
    category_signed: dict[str, float] = {}
    signed_scores: list[float] = []
    positive_strong = False
    negative_strong = False
    seen: set[str] = set()
    for event in events:
        if not isinstance(event, Mapping) or event.get("is_duplicate"):
            continue
        event_id = str(event.get("event_id") or "")
        if event_id in seen:
            continue
        if not event_visible_at(event, reference):
            continue
        effective = event_effective_time(event)
        if effective < window_start:
            continue
        seen.add(event_id)
        decay, _ = recency_decay(as_of=reference, effective_time=effective, half_life_hours=half_life_hours)
        sentiment_score = _clamp(float(event.get("sentiment_score") or 0.0), -1.0, 1.0)
        materiality = _clamp(float(event.get("materiality") or 0.0), 0.0, 1.0)
        relevance = _clamp(float(event.get("relevance") or (0.35 if not event.get("relevance") else 0.0)), 0.0, 1.0)
        signed = round(100.0 * sentiment_score * materiality * relevance * decay, 2)
        category = str(event.get("category") or "general")
        sentiment = str(event.get("sentiment") or "neutral")
        by_category[category] = by_category.get(category, 0) + 1
        by_sentiment[sentiment] = by_sentiment.get(sentiment, 0) + 1
        category_signed[category] = round(category_signed.get(category, 0.0) + signed, 2)
        signed_scores.append(signed)
        polarity = _strong_polarity(event)
        if polarity == "positive":
            positive_strong = True
        elif polarity == "negative":
            negative_strong = True
    raw_sum = round(sum(signed_scores), 2)
    conflict = bool(positive_strong and negative_strong)
    penalty = CONFLICT_DAMPENING if conflict else 1.0
    return {
        "as_of": iso_utc(reference),
        "window_hours": window,
        "half_life_hours": half_life_hours,
        "event_count": len(signed_scores),
        "primary_only": True,
        "by_category": dict(sorted(by_category.items())),
        "by_sentiment": dict(sorted(by_sentiment.items())),
        "category_signed_scores": dict(sorted(category_signed.items())),
        "raw_signed_score_sum": raw_sum,
        "conflict_detected": conflict,
        "conflict_penalty_factor": penalty,
        "net_signed_score": round(raw_sum * penalty, 2),
        "calibrated_probability": False,
        "heuristic_only": True,
        "explanation": {
            "formula": "Sum of decayed event-level signed scores over primary visible events in window; 0.5 conflict dampening when strong positive and negative events coexist.",
            "disclaimer": DISCLAIMER,
        },
        "disclaimer": DISCLAIMER,
    }
