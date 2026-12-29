"""Shared API/research event formatting with explicit heuristic disclosures."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable, Mapping

from backend.core.market_time import IST
from backend.news import RULESET_VERSION, SCORE_METHOD
from backend.news.ai import AI_DISABLED_NOTE
from backend.news.scoring import DISCLAIMER, compute_scores, event_effective_time, event_visible_at
from backend.news.text import iso_utc, parse_stored_utc

DISCLOSURES: tuple[str, ...] = (
    "News intelligence is research context only. News scores never affect PAPER signals, entry/exit rules, risk limits or order placement.",
    "Scores are deterministic heuristics, not validated probabilities, investment advice or trading signals.",
    "External news content is untrusted input. Headlines and summaries are stripped to bounded plain text; links open the original source with attribution.",
    "Only public, free feeds and explicitly authorized imports are accepted. No paid subscriptions, paywall bypass or authenticated scraping is used.",
    "LIVE_AUTO remains disabled and news processing never imports broker credentials, account data or execution journals.",
)
LOOK_AHEAD_GUARD = (
    "Point-in-time guard: an event is visible only when published_at <= as_of AND first_observed_at <= as_of; "
    "effective_time = max(published_at, first_observed_at); corrections observed after as_of are reverted; "
    "stored symbol matches are used without applying a later universe; scores decay at as_of."
)


def format_ai(value: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {
            "enabled": False,
            "attempted": False,
            "accepted": False,
            "applied_to_scores": False,
            "provider": "null",
            "fallback": "deterministic_heuristics",
            "note": AI_DISABLED_NOTE,
        }
    return dict(value)


def format_event(
    event: Mapping[str, Any],
    *,
    as_of: datetime,
    matches: Iterable[Mapping[str, Any]] | None = None,
    research: bool = False,
    corrections_applied: int = 0,
) -> dict[str, Any]:
    """Serialize an event with current (or reconstructed) matching and scores."""
    match_list = list(matches if matches is not None else event.get("matches") or [])
    effective = event_effective_time(event)
    published = parse_stored_utc(event["published_at"])
    first_observed = parse_stored_utc(event["first_observed_at"])
    symbols = [
        {
            "symbol": str(match.get("symbol") or ""),
            "confidence": round(float(match.get("confidence") or 0.0), 4),
            "match_type": str(match.get("match_type") or ""),
            "matched_text": str(match.get("matched_text") or ""),
            "review_required": bool(match.get("review_required")),
            "explanation": dict(match.get("explanation") or {}),
            "calibrated_probability": False,
            "confidence_basis": "deterministic rule strength, not a probability",
        }
        for match in match_list
        if match.get("symbol")
    ]
    scores = compute_scores(event, as_of=as_of, matches=match_list)
    output: dict[str, Any] = {
        "event_id": event.get("event_id"),
        "provider_id": event.get("provider_id"),
        "source_name": event.get("source_name"),
        "source_url": event.get("source_url") or None,
        "external_id": event.get("external_id"),
        "url": event.get("url") or None,
        "title": event.get("title"),
        "summary": event.get("summary"),
        "published_at": event.get("published_at"),
        "published_at_ist": published.astimezone(IST).isoformat(),
        "published_at_raw": event.get("published_at_raw") or None,
        "published_at_inferred": bool(event.get("published_at_inferred")),
        "published_at_clamped": bool(event.get("published_at_clamped")),
        "first_observed_at": event.get("first_observed_at"),
        "first_observed_at_ist": first_observed.astimezone(IST).isoformat(),
        "effective_time": iso_utc(effective),
        "effective_time_ist": effective.astimezone(IST).isoformat(),
        "is_duplicate": bool(event.get("is_duplicate")),
        "duplicate_of": event.get("duplicate_of"),
        "duplicate_reason": event.get("duplicate_reason"),
        "scope": event.get("scope"),
        "category": event.get("category"),
        "sentiment": event.get("sentiment"),
        "sentiment_score": round(float(event.get("sentiment_score") or 0.0), 4),
        "materiality": round(float(event.get("materiality") or 0.0), 4),
        "relevance": round(float(event.get("relevance") or 0.0), 4),
        "heuristic_confidence": round(float(event.get("heuristic_confidence") or 0.0), 4),
        "calibrated_probability": False,
        "review_required": bool(event.get("review_required")),
        "primary_symbol": event.get("primary_symbol"),
        "sectors": list(event.get("sectors") or []),
        "symbols": symbols,
        "matches": symbols,
        "scores": scores,
        "classification": event.get("classification") or {},
        "explanations": event.get("explanations") or {},
        "source_meta": event.get("source_meta") or {},
        "ai": format_ai(event.get("ai")),
        "fetched_via": event.get("fetched_via"),
        "score_method": SCORE_METHOD,
        "ruleset": (event.get("classification") or {}).get("ruleset", RULESET_VERSION),
        "score_disclaimer": DISCLAIMER,
    }
    if research:
        output["as_of"] = iso_utc(as_of)
        output["visible_at_as_of"] = event_visible_at(event, as_of)
        output["corrections_applied"] = corrections_applied
        output["look_ahead_safe"] = True
        # Never leak post-as_of observation/update metadata into research output.
        for key in ("external_id", "source_meta", "published_at_raw"):
            output.pop(key, None)
    else:
        output["last_observed_at"] = event.get("last_observed_at")
        output["last_updated_at"] = event.get("last_updated_at")
    return output
