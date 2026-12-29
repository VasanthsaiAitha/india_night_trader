"""Dashboard-only alert evaluation for Breaking News Intelligence.

Alerts are persisted in the isolated news SQLite journal. There are no email,
push, webhook, SMS or broker notifications; operators review alerts only in the
authenticated loopback dashboard. Duplicate alerts are suppressed by a stable
dedupe key and update the existing row's evidence and occurrence count.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from backend.core.market_time import IST, UTC
from backend.news import NewsRecordNotFound
from backend.news.research import normalize_symbol
from backend.news.scoring import aggregate_events_for_symbol, compute_scores
from backend.news.text import clean_label, iso_utc, parse_aware_timestamp, parse_stored_utc

DEFAULT_ALERT_PREFERENCES: dict[str, Any] = {
    "enabled": True,
    "event_alerts_enabled": True,
    "conflict_alerts_enabled": True,
    "provider_alerts_enabled": True,
    "min_impact_score": 25.0,
    "high_severity_impact_score": 50.0,
    "min_materiality": 0.45,
    "negative_materiality_threshold": 0.60,
    "conflict_min_event_count": 2,
    "scan_window_hours": 72.0,
    "max_scan_events": 500,
    "max_alerts_per_scan": 75,
    "watched_symbols": [],
    "muted_symbols": [],
}

_BOOL_FIELDS = (
    "enabled", "event_alerts_enabled", "conflict_alerts_enabled", "provider_alerts_enabled",
)
_FLOAT_RANGES = {
    "min_impact_score": (1.0, 100.0),
    "high_severity_impact_score": (1.0, 100.0),
    "min_materiality": (0.0, 1.0),
    "negative_materiality_threshold": (0.0, 1.0),
    "scan_window_hours": (1.0, 168.0),
}
_INT_RANGES = {
    "conflict_min_event_count": (2, 20),
    "max_scan_events": (10, 2000),
    "max_alerts_per_scan": (1, 200),
}


def _symbol_list(value: Any, field: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{field} must be a list of NSE symbols.")
    symbols: list[str] = []
    for item in value:
        text = str(item or "").strip()
        if not text:
            continue
        symbol = normalize_symbol(text)
        if symbol not in symbols:
            symbols.append(symbol)
    return sorted(symbols)


def validate_alert_preferences(
    payload: Mapping[str, Any] | None,
    *,
    current: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    if payload is not None and not isinstance(payload, Mapping):
        raise ValueError("Alert preferences must be a JSON object.")
    merged = dict(DEFAULT_ALERT_PREFERENCES)
    if current:
        for key in merged:
            if key in current:
                merged[key] = current[key]
    for key, value in (payload or {}).items():
        if key not in merged:
            raise ValueError(f"Unknown alert preference: {key}.")
        if key in _BOOL_FIELDS:
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be a boolean.")
            merged[key] = value
        elif key in _FLOAT_RANGES:
            low, high = _FLOAT_RANGES[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"{key} must be a number.")
            number = float(value)
            if not (low <= number <= high):
                raise ValueError(f"{key} must be between {low:g} and {high:g}.")
            merged[key] = number
        elif key in _INT_RANGES:
            low, high = _INT_RANGES[key]
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{key} must be an integer.")
            if not (low <= value <= high):
                raise ValueError(f"{key} must be between {low} and {high}.")
            merged[key] = int(value)
        elif key in ("watched_symbols", "muted_symbols"):
            merged[key] = _symbol_list(value, key)
    if merged["high_severity_impact_score"] < merged["min_impact_score"]:
        raise ValueError("high_severity_impact_score must be at least min_impact_score.")
    return merged


def _event_evidence(event: Mapping[str, Any], scores: Mapping[str, Any], *, reference: datetime) -> dict[str, Any]:
    matches = list(event.get("matches") or [])
    return {
        "event_id": event.get("event_id"),
        "provider_id": event.get("provider_id"),
        "source_name": event.get("source_name"),
        "url": event.get("url") or None,
        "title": event.get("title"),
        "published_at": event.get("published_at"),
        "first_observed_at": event.get("first_observed_at"),
        "effective_time": scores.get("effective_time"),
        "age_hours": scores.get("age_hours"),
        "category": event.get("category"),
        "sentiment": event.get("sentiment"),
        "sentiment_score": round(float(event.get("sentiment_score") or 0.0), 4),
        "materiality": round(float(event.get("materiality") or 0.0), 4),
        "relevance": round(float(event.get("relevance") or 0.0), 4),
        "impact_score": float((scores.get("event") or {}).get("impact_score") or 0.0),
        "signed_score": float((scores.get("event") or {}).get("signed_score") or 0.0),
        "heuristic_confidence": round(float(event.get("heuristic_confidence") or 0.0), 4),
        "symbols": [
            {"symbol": match.get("symbol"), "confidence": match.get("confidence")}
            for match in matches
            if match.get("symbol")
        ],
        "evaluated_at": iso_utc(reference),
        "disclaimer": "Heuristic research alert only; not a trading signal or calibrated probability.",
    }


class AlertService:
    """Evaluate and manage dashboard-only news alerts."""

    def __init__(
        self,
        journal,
        *,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.journal = journal
        self._now = now_fn or (lambda: datetime.now(UTC))

    def _reference_now(self) -> datetime:
        value = self._now()
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    def preferences(self) -> dict[str, Any]:
        stored = self.journal.alert_preferences()
        return validate_alert_preferences(None, current=stored)

    def update_preferences(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        current = self.preferences()
        validated = validate_alert_preferences(payload, current=current)
        now_iso = iso_utc(self._reference_now())
        self.journal.save_alert_preferences(validated, updated_at=now_iso)
        return validated

    def list_alerts(
        self,
        *,
        status: str | None = None,
        severity: str | None = None,
        alert_type: str | None = None,
        symbol: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        normalized_status = None
        if status is not None and str(status).strip():
            normalized_status = str(status).strip().lower()
            if normalized_status not in ("unread", "acknowledged", "dismissed"):
                raise ValueError("status must be unread, acknowledged or dismissed.")
        normalized_severity = None
        if severity is not None and str(severity).strip():
            normalized_severity = str(severity).strip().lower()
            if normalized_severity not in ("low", "medium", "high"):
                raise ValueError("severity must be low, medium or high.")
        normalized_type = None
        if alert_type is not None and str(alert_type).strip():
            normalized_type = clean_label(alert_type, max_length=60) or None
        normalized_symbol = normalize_symbol(symbol) if symbol and str(symbol).strip() else None
        alerts = self.journal.list_alerts(
            status=normalized_status,
            severity=normalized_severity,
            alert_type=normalized_type,
            symbol=normalized_symbol,
            limit=limit,
        )
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": True,
            "external_notifications": "disabled_dashboard_only",
            "counts": self.journal.alert_counts(),
            "filters": {
                "status": normalized_status,
                "severity": normalized_severity,
                "alert_type": normalized_type,
                "symbol": normalized_symbol,
                "limit": max(1, min(int(limit), 500)),
            },
            "count": len(alerts),
            "alerts": alerts,
            "preferences": self.preferences(),
        }

    def set_status(self, alert_id: str, status: str) -> dict[str, Any]:
        cleaned = clean_label(alert_id, max_length=80)
        if not cleaned:
            raise ValueError("alert_id is required.")
        updated = self.journal.update_alert_status(
            cleaned, status, at=iso_utc(self._reference_now())
        )
        if updated is None:
            raise NewsRecordNotFound("News alert was not found.")
        return {
            "alert": updated,
            "counts": self.journal.alert_counts(),
        }

    def _matches_watchlist(self, event: Mapping[str, Any], prefs: Mapping[str, Any]) -> bool:
        symbols = {
            str(match.get("symbol") or "").upper()
            for match in event.get("matches") or []
            if match.get("symbol")
        }
        if event.get("primary_symbol"):
            symbols.add(str(event["primary_symbol"]).upper())
        muted = set(prefs.get("muted_symbols") or [])
        watched = set(prefs.get("watched_symbols") or [])
        if symbols and symbols & muted:
            return False
        if not watched:
            return True
        if not symbols:
            return False
        return bool(symbols & watched)

    def evaluate(self, *, as_of: datetime | str | None = None) -> dict[str, Any]:
        reference = (
            parse_aware_timestamp(as_of, field_name="as_of")
            if isinstance(as_of, str)
            else (as_of.astimezone(UTC) if as_of is not None and as_of.tzinfo else (as_of.replace(tzinfo=UTC) if as_of is not None else self._reference_now()))
        )
        as_of_iso = iso_utc(reference)
        prefs = self.preferences()
        if not prefs.get("enabled"):
            return {
                "generated_at": as_of_iso,
                "as_of": as_of_iso,
                "enabled": False,
                "scanned_events": 0,
                "created_count": 0,
                "updated_count": 0,
                "alerts": [],
                "counts": self.journal.alert_counts(),
            }
        window_hours = float(prefs["scan_window_hours"])
        window_start = reference - timedelta(hours=window_hours)
        events = self.journal.summary_candidates(
            as_of=as_of_iso,
            window_start=iso_utc(window_start),
            include_duplicates=False,
            limit=min(int(prefs["max_scan_events"]), 2000),
        )
        drafts: list[dict[str, Any]] = []
        max_alerts = int(prefs["max_alerts_per_scan"])
        if prefs.get("event_alerts_enabled"):
            for event in events:
                if len(drafts) >= max_alerts:
                    break
                if not self._matches_watchlist(event, prefs):
                    continue
                materiality = float(event.get("materiality") or 0.0)
                if materiality < float(prefs["min_materiality"]):
                    continue
                scores = compute_scores(event, as_of=reference, matches=event.get("matches") or [])
                impact = float((scores.get("event") or {}).get("impact_score") or 0.0)
                if impact < float(prefs["min_impact_score"]):
                    continue
                sentiment = str(event.get("sentiment") or "neutral")
                evidence = _event_evidence(event, scores, reference=reference)
                if (
                    sentiment == "negative"
                    and materiality >= float(prefs["negative_materiality_threshold"])
                ):
                    alert_type = "material_negative_event"
                    severity = "high"
                    title = f"Material negative news: {event.get('primary_symbol') or event.get('source_name') or 'market'}"
                else:
                    alert_type = "high_impact_event"
                    severity = (
                        "high"
                        if impact >= float(prefs["high_severity_impact_score"])
                        else "medium"
                    )
                    title = f"High-impact news: {event.get('primary_symbol') or event.get('source_name') or 'market'}"
                symbols = evidence.get("symbols") or []
                symbol = str(event.get("primary_symbol") or (symbols[0]["symbol"] if symbols else "") or "") or None
                drafts.append({
                    "alert_id": f"na_{event.get('event_id')}_{alert_type}"[:64],
                    "dedupe_key": f"event:{event.get('event_id')}:{alert_type}",
                    "alert_type": alert_type,
                    "severity": severity,
                    "symbol": symbol,
                    "event_id": event.get("event_id"),
                    "title": title,
                    "message": (
                        f"{event.get('title')} (sentiment {sentiment}, materiality {materiality:.2f}, "
                        f"impact {impact:.2f} heuristic)."
                    ),
                    "source_name": str(event.get("source_name") or ""),
                    "source_url": str(event.get("url") or ""),
                    "evidence": evidence,
                })
        if prefs.get("conflict_alerts_enabled") and len(drafts) < max_alerts:
            symbols = sorted({
                str(match.get("symbol") or "")
                for event in events
                for match in event.get("matches") or []
                if match.get("symbol")
            })
            for symbol in symbols:
                if len(drafts) >= max_alerts:
                    break
                if not self._matches_watchlist({"matches": [{"symbol": symbol}], "primary_symbol": symbol}, prefs):
                    continue
                aggregate = aggregate_events_for_symbol(
                    events, symbol, as_of=reference, window_hours=window_hours
                )
                if not aggregate.get("conflict_detected"):
                    continue
                if int(aggregate.get("event_count") or 0) < int(prefs["conflict_min_event_count"]):
                    continue
                positive = int(aggregate.get("positive_event_count") or 0)
                negative = int(aggregate.get("negative_event_count") or 0)
                severity = "high" if negative >= 2 else "medium"
                session_date = reference.astimezone(IST).date().isoformat()
                drafts.append({
                    "alert_id": f"na_conflict_{symbol}_{session_date}"[:64],
                    "dedupe_key": f"conflict:{symbol}:{session_date}",
                    "alert_type": "symbol_conflict",
                    "severity": severity,
                    "symbol": symbol,
                    "event_id": None,
                    "title": f"Conflicting news for {symbol}",
                    "message": (
                        f"{symbol} has {positive} positive and {negative} negative material news "
                        f"items in the last {window_hours:g}h; net signed score "
                        f"{aggregate.get('net_signed_score')} (0.5x conflict dampening applied)."
                    ),
                    "source_name": "News Intelligence aggregate",
                    "source_url": "",
                    "evidence": {
                        "symbol": symbol,
                        "as_of": as_of_iso,
                        "event_count": aggregate.get("event_count"),
                        "positive_event_count": positive,
                        "negative_event_count": negative,
                        "conflict_detected": True,
                        "conflict_penalty_factor": aggregate.get("conflict_penalty_factor"),
                        "net_signed_score": aggregate.get("net_signed_score"),
                        "raw_signed_score_sum": aggregate.get("raw_signed_score_sum"),
                        "conflicting_event_ids": aggregate.get("conflicting_event_ids"),
                        "disclaimer": "Heuristic conflict alert only; not a trading signal.",
                    },
                })
        results: list[dict[str, Any]] = []
        created = 0
        updated = 0
        for draft in drafts:
            result = self.journal.upsert_alert(draft, now=as_of_iso)
            if result.get("created"):
                created += 1
            else:
                updated += 1
            results.append(result)
        return {
            "generated_at": iso_utc(self._reference_now()),
            "as_of": as_of_iso,
            "enabled": True,
            "scanned_events": len(events),
            "created_count": created,
            "updated_count": updated,
            "alerts": results,
            "counts": self.journal.alert_counts(),
        }

    def record_provider_failures(self, providers: list[Mapping[str, Any]], *, at: datetime) -> list[dict[str, Any]]:
        prefs = self.preferences()
        if not prefs.get("enabled") or not prefs.get("provider_alerts_enabled"):
            return []
        now_iso = iso_utc(at)
        results: list[dict[str, Any]] = []
        for provider in providers or []:
            if provider.get("status") != "error":
                continue
            provider_id = str(provider.get("provider_id") or "unknown")
            name = str(provider.get("name") or provider_id)
            status_code = provider.get("status_code")
            error = str(provider.get("error") or provider.get("error_code") or "Provider fetch failed.")
            severity = "high" if status_code in (401, 403, 429) else "medium"
            draft = {
                "alert_id": f"na_provider_{provider_id}"[:64],
                "dedupe_key": f"provider_failure:{provider_id}",
                "alert_type": "provider_failure",
                "severity": severity,
                "symbol": None,
                "event_id": None,
                "title": f"Provider fetch failure: {name}",
                "message": error,
                "source_name": name,
                "source_url": "",
                "evidence": {
                    "provider_id": provider_id,
                    "status": provider.get("status"),
                    "status_code": status_code,
                    "error_code": provider.get("error_code"),
                    "error": error,
                    "next_allowed_at": provider.get("next_allowed_at"),
                    "retry_after_seconds": provider.get("retry_after_seconds"),
                    "at": now_iso,
                    "note": "Provider failures degrade independently; scheduler refreshes are backoff-aware.",
                },
            }
            results.append(self.journal.upsert_alert(draft, now=now_iso))
        return results
