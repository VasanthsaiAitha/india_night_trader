"""Breaking News Intelligence orchestration service.

This service owns provider refresh orchestration, duplicate detection,
deterministic classification/scoring, optional supplementary AI assessment,
operator-authorized imports and read-only query formatting. It never imports
broker, execution, strategy or order modules and its output is research
context only.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import math
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Callable, Mapping

from backend.core.market_time import IST, UTC
from backend.news import RULESET_VERSION, SCORE_METHOD
from backend.news.ai import LocalHTTPAnalyzer, NewsAnalyzer, NullAnalyzer
from backend.news.alerts import AlertService
from backend.news.classification import CATEGORIES, SCOPES, SENTIMENTS, classify_event
from backend.news.config import NewsSettings
from backend.news.grouping import STRUCTURED_CATEGORIES, contract_signature, same_contract
from backend.news.formatting import DISCLOSURES, format_event
from backend.news.matching import is_known_symbol, known_symbols, match_symbols
from backend.news.permissions import (
    BUILTIN_PERMISSION_IDS,
    PERMISSION_CHECK_DATE,
    collection_gate,
    provider_permission_records,
)
from backend.news.providers import (
    BUILTIN_BY_ID,
    BUILTIN_PROVIDERS,
    FeedProvider,
    NewsHTTPFetcher,
    NewsItem,
    ProviderFetchError,
)
from backend.news.quality import QualityService
from backend.news.reports import REPORT_TYPES, ReportService
from backend.news.research import ResearchService, normalize_symbol
from backend.news.scheduler import Scheduler, SchedulerStateError
from backend.news.scoring import (
    RECENCY_HALF_LIFE_HOURS,
    aggregate_events_for_symbol,
    aggregate_market,
    compute_scores,
)
from backend.news.text import (
    canonical_json_sha256,
    clean_label,
    clean_summary,
    clean_title,
    content_sha256,
    iso_utc,
    normalize_url,
    parse_aware_timestamp,
    parse_published_at,
    parse_stored_utc,
    title_dedupe_key,
    title_tokens,
    titles_near_duplicate,
    url_dedupe_key,
)
from backend.news.trading_research import TradingResearchService
from backend.persistence.news_journal import NewsJournal

logger = logging.getLogger(__name__)

IMPORT_PROVIDER_ID = "authorized_import"
MAX_IMPORT_RECORDS = 500
MAX_REJECTED_DETAILS = 25
NEAR_DUPLICATE_THRESHOLD = 0.9
PROVIDER_BACKOFF_MIN_SECONDS = 60
PROVIDER_BACKOFF_MAX_SECONDS = 3600
PROVIDER_RECENT_DEDUPE_LIMIT = 1000


class NewsCooldownError(Exception):
    """Global or in-progress refresh cooldown with Retry-After seconds."""

    def __init__(self, retry_after_seconds: int, message: str) -> None:
        super().__init__(message)
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        self.message = message


class NewsConflictError(Exception):
    """A refresh is already running."""


class NewsNotFound(Exception):
    """Requested news event does not exist."""


class NewsAuthorizationError(Exception):
    """Operator authorization is required for import workflows."""


def _catalog() -> dict[str, list[str]]:
    return {
        "categories": list(CATEGORIES),
        "sentiments": list(SENTIMENTS),
        "scopes": list(SCOPES),
    }


def _parse_optional_timestamp(value: str | None, field_name: str) -> str | None:
    if value is None or not str(value).strip():
        return None
    return iso_utc(parse_aware_timestamp(value, field_name=field_name))


def _compact_aggregate(aggregate: Mapping[str, Any], *, contributions_limit: int = 25) -> dict[str, Any]:
    output = dict(aggregate)
    contributions = list(aggregate.get("contributions") or [])
    output["contributions_total"] = len(contributions)
    output["contributions"] = contributions[: max(1, contributions_limit)]
    output["contributions_truncated"] = len(contributions) > len(output["contributions"])
    return output


class NewsService:
    """High-level operations for refresh, import, feed, detail, summary and research."""

    def __init__(
        self,
        journal: NewsJournal,
        settings: NewsSettings | None = None,
        *,
        fetcher: NewsHTTPFetcher | None = None,
        analyzer: NewsAnalyzer | None = None,
        now_fn: Callable[[], datetime] | None = None,
        permission_lookup: Callable[[str], Mapping[str, Any]] | None = None,
    ) -> None:
        self.journal = journal
        self.settings = settings or NewsSettings.from_env()
        self._now = now_fn or (lambda: datetime.now(UTC))
        self.fetcher = fetcher or NewsHTTPFetcher(
            timeout=self.settings.timeout_seconds,
            max_bytes=self.settings.max_feed_bytes,
            now_fn=self._now,
        )
        self._ai_config_error: str | None = None
        if analyzer is not None:
            self.analyzer = analyzer
        elif self.settings.ai_enabled:
            try:
                self.analyzer = LocalHTTPAnalyzer(
                    url=self.settings.ai_url,
                    model=self.settings.ai_model,
                    timeout=self.settings.ai_timeout_seconds,
                )
            except ValueError as exc:
                self.analyzer = NullAnalyzer()
                self._ai_config_error = str(exc)
        else:
            self.analyzer = NullAnalyzer()
        self._refresh_lock = threading.Lock()
        self._permission_lookup = permission_lookup
        self.research = ResearchService(self.journal)
        dynamic_now = lambda: self._now()
        self.alerts = AlertService(self.journal, now_fn=dynamic_now)
        self.reports = ReportService(self.journal, now_fn=dynamic_now)
        self.quality = QualityService(self.journal, now_fn=dynamic_now)
        self.trading_research = TradingResearchService(self.journal, now_fn=dynamic_now)
        self.scheduler = Scheduler(self, permission_lookup=permission_lookup)
        self._sync_provider_permissions()

    # ----------------------------------------------------------- permissions
    def _sync_provider_permissions(self) -> None:
        try:
            self.journal.sync_provider_permissions(
                provider_permission_records(),
                updated_at=iso_utc(self._reference_now()),
            )
        except Exception:
            logger.exception("Failed to mirror provider permissions into the news journal")

    def permissions(self) -> dict[str, Any]:
        now_iso = iso_utc(self._reference_now())
        records = self.journal.list_provider_permissions()
        gate = collection_gate(
            self.settings.enabled_provider_ids,
            lookup=self._permission_lookup,
        )
        return {
            "generated_at": now_iso,
            "read_only": True,
            "triggers_provider_requests": False,
            "checked_at": PERMISSION_CHECK_DATE,
            "builtin_provider_ids": list(BUILTIN_PERMISSION_IDS),
            "enabled_provider_ids": list(self.settings.enabled_provider_ids),
            "providers": records,
            "by_id": {str(item["provider_id"]): item for item in records},
            "collection_gate": gate,
            "verified_live_collection_provider_ids": [
                str(item["provider_id"]) for item in records if item.get("live_collection_allowed")
            ],
            "scheduled_collection_ready": bool(gate.get("eligible")),
            "disclosure": (
                "Providers marked live_collection_allowed=true require documented written permission "
                "covering automated scheduled collection, excerpt storage and archival retention. "
                "All built-in feeds remain disabled for scheduled live collection until verified."
            ),
        }

    @staticmethod
    def _compact_alert_evaluation(evaluation: Mapping[str, Any]) -> dict[str, Any]:
        evaluation = evaluation or {}
        error = evaluation.get("error")
        return {
            "evaluated": error is None,
            "enabled": bool(evaluation.get("enabled", True)),
            "scanned_events": int(evaluation.get("scanned_events") or 0),
            "created_count": int(evaluation.get("created_count") or 0),
            "updated_count": int(evaluation.get("updated_count") or 0),
            "unread": int((evaluation.get("counts") or {}).get("unread") or 0),
            "error": error,
        }

    def _evaluate_alerts_after_write(
        self,
        reference: datetime,
        *,
        providers: list[Mapping[str, Any]] | None = None,
    ) -> dict[str, Any]:
        try:
            provider_alerts = []
            if providers:
                provider_alerts = self.alerts.record_provider_failures(providers, at=reference)
            evaluation = self.alerts.evaluate(as_of=reference)
            summary = self._compact_alert_evaluation(evaluation)
            summary["provider_alerts_recorded"] = len(provider_alerts)
            return summary
        except Exception as exc:
            logger.exception("News alert evaluation failed after news write")
            error = clean_label(str(exc), max_length=200) or exc.__class__.__name__
            return {
                "evaluated": False,
                "enabled": True,
                "scanned_events": 0,
                "created_count": 0,
                "updated_count": 0,
                "unread": 0,
                "provider_alerts_recorded": 0,
                "error": error,
            }

    # ----------------------------------------------------------- time/state
    def _reference_now(self) -> datetime:
        value = self._now()
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)

    def _ai_status(self) -> dict[str, Any]:
        status = dict(self.analyzer.status())
        if self._ai_config_error:
            status["requested_enabled"] = True
            status["enabled"] = False
            status["config_error"] = self._ai_config_error
            status["provider"] = "invalid_config"
            status["note"] = (
                "AI analysis was requested but its configuration is invalid; "
                "deterministic heuristics remain authoritative."
            )
        return status

    def _global_cooldown(self, now: datetime) -> tuple[int, str | None]:
        if self.settings.refresh_cooldown_seconds <= 0:
            return 0, None
        last_run = self.journal.latest_ingest_run()
        if not last_run:
            return 0, None
        providers = last_run.get("providers") or []
        if not any(
            item.get("status") in ("ok", "not_modified", "error") for item in providers
        ):
            # A run where no provider touched the network (all skipped or none enabled)
            # did not start a refresh cooldown.
            return 0, None
        try:
            last_start = parse_stored_utc(last_run["started_at"])
        except (KeyError, TypeError, ValueError):
            return 0, None
        allowed = last_start + timedelta(seconds=self.settings.refresh_cooldown_seconds)
        if allowed <= now:
            return 0, None
        remaining = max(1, math.ceil((allowed - now).total_seconds()))
        return remaining, iso_utc(allowed)

    # ----------------------------------------------------------- ingestion
    @staticmethod
    def _event_id(provider_id: str, external_id: str) -> str:
        return "nw_" + content_sha256(f"{provider_id}\x00{external_id}")[:24]

    def _dedupe_decision(
        self,
        *,
        title: str,
        summary: str,
        category: str,
        published_at: datetime,
        provider_id: str,
        matches: list[dict[str, Any]],
        title_key: str,
        url_key: str,
        event_id: str,
        observed_at: datetime,
    ) -> tuple[bool, str | None, str | None, dict[str, Any]]:
        candidates = self.journal.find_duplicate_candidates(
            title_key, url_key, exclude_event_id=event_id, limit=10
        )
        for candidate in candidates:
            if (
                title_key and candidate.get("title_key") == title_key
                and abs(published_at - parse_stored_utc(candidate["published_at"])) <= timedelta(days=2)
            ):
                return True, candidate["event_id"], "same_title_key", {
                    "reason": "same_title_key",
                    "matched_event_id": candidate["event_id"],
                    "matched_title": candidate.get("title") or "",
                }
        for candidate in candidates:
            if url_key and candidate.get("url_key") == url_key:
                return True, candidate["event_id"], "same_url_key", {
                    "reason": "same_url_key",
                    "matched_event_id": candidate["event_id"],
                    "matched_title": candidate.get("title") or "",
                }
        since = iso_utc(observed_at - timedelta(days=self.settings.dedupe_near_window_days))
        recent = self.journal.recent_primary_events(
            since=since, limit=PROVIDER_RECENT_DEDUPE_LIMIT
        )
        current = {
            "title": title, "summary": summary, "category": category,
            "published_at": iso_utc(published_at), "provider_id": provider_id, "matches": matches,
        }
        contract_key = contract_signature(current)
        for candidate in recent:
            if candidate["event_id"] == event_id:
                continue
            if contract_key and same_contract(current, contract_key, candidate):
                return True, candidate["event_id"], "same_contract_announcement", {
                    "reason": "same_contract_announcement",
                    "matched_event_id": candidate["event_id"],
                    "matched_title": candidate["title"],
                    "ruleset": "news-event-group-v1",
                }
            if (
                abs(published_at - parse_stored_utc(candidate["published_at"])) <= timedelta(days=2)
                and (
                    (category == candidate["category"] == "earnings"
                     and title_tokens(title) == title_tokens(candidate["title"])
                     and sorted(re.findall(r"\d+(?:\.\d+)?", title))
                     == sorted(re.findall(r"\d+(?:\.\d+)?", candidate["title"])))
                    or (category not in STRUCTURED_CATEGORIES
                        and candidate["category"] not in STRUCTURED_CATEGORIES)
                )
                and titles_near_duplicate(
                    title, candidate["title"], threshold=NEAR_DUPLICATE_THRESHOLD
                )
            ):
                return True, candidate["event_id"], "near_duplicate_title", {
                    "reason": "near_duplicate_title",
                    "matched_event_id": candidate["event_id"],
                    "matched_title": candidate.get("title") or "",
                    "threshold": NEAR_DUPLICATE_THRESHOLD,
                }
        return False, None, None, {"reason": None}

    def _ai_skipped(self, note: str) -> dict[str, Any]:
        return {
            "enabled": True,
            "attempted": False,
            "accepted": False,
            "applied_to_scores": False,
            "provider": self.analyzer.provider,
            "model": self.analyzer.model,
            "assessment": None,
            "error": None,
            "fallback": "deterministic_heuristics",
            "note": note,
        }

    def _ai_assessment(
        self,
        payload: Mapping[str, Any],
        deterministic: Mapping[str, Any],
        *,
        ai_budget: dict[str, int] | None,
        is_duplicate: bool,
    ) -> dict[str, Any] | None:
        if not self.analyzer.enabled:
            return None
        if is_duplicate:
            return self._ai_skipped(
                "AI analysis skipped for a duplicate event; deterministic heuristics remain authoritative."
            )
        if ai_budget is not None and int(ai_budget.get("remaining", 0)) <= 0:
            return self._ai_skipped(
                "AI item budget for this ingest was reached; deterministic heuristics remain authoritative."
            )
        if ai_budget is not None:
            ai_budget["remaining"] = int(ai_budget.get("remaining", 0)) - 1
        article = {
            "title": payload.get("title"),
            "summary": payload.get("summary"),
            "source_name": payload.get("source_name"),
            "published_at": payload.get("published_at"),
        }
        return self.analyzer.analyze(article, deterministic)

    def _ingest_item(
        self,
        item: NewsItem,
        *,
        observed_at: datetime,
        fetched_via: str,
        ai_budget: dict[str, int] | None,
        provider: FeedProvider | None = None,
    ) -> dict[str, Any]:
        observed_iso = iso_utc(observed_at)
        provider_id = clean_label(item.provider_id, max_length=80, fallback=IMPORT_PROVIDER_ID)
        source_name = clean_label(item.source_name, max_length=160, fallback="Unknown source")
        source_url = normalize_url(item.source_url or "") or ""
        title = clean_title(item.title)
        if not title:
            raise ValueError("missing_title")
        summary = clean_summary(item.summary)
        url = normalize_url(item.url or "") or ""
        url_key = url_dedupe_key(url)
        title_key = title_dedupe_key(title)
        if not title_key:
            raise ValueError("missing_title")
        external_id = (
            clean_label(item.external_id, max_length=512) or url_key or title_key
        )[:512]
        if not external_id:
            raise ValueError("missing_external_id")

        existing = self.journal.event_for_source(provider_id, external_id)
        if existing is not None:
            event_id = str(existing["event_id"])
        else:
            event_id = self._event_id(provider_id, external_id)

        if item.published_at is not None:
            parsed_pub = item.published_at.astimezone(UTC)
            hash_pub: str | None = iso_utc(parsed_pub)
            published_dt = parsed_pub
            published_raw = clean_label(item.published_at_raw, max_length=120)
            inferred = False
            clamped = False
            if published_dt > observed_at:
                published_dt = observed_at
                clamped = True
        elif existing is not None and existing.get("published_at_inferred"):
            published_dt = parse_stored_utc(existing["published_at"])
            hash_pub = str(existing["published_at"])
            published_raw = clean_label(existing.get("published_at_raw"), max_length=120)
            inferred = True
            clamped = bool(existing.get("published_at_clamped"))
        else:
            published_dt = observed_at
            hash_pub = None
            published_raw = clean_label(item.published_at_raw, max_length=120)
            inferred = True
            clamped = False

        content_hash = canonical_json_sha256({
            "title": title,
            "summary": summary,
            "url": url,
            "source_name": source_name,
            "published_at": hash_pub,
        })
        if existing is not None and existing.get("content_hash") == content_hash:
            return self.journal.save_event(
                {"event_id": event_id, "content_hash": content_hash},
                observed_at=observed_iso,
            )

        match_result = match_symbols(title, summary)
        matches = list(match_result["matches"])
        classification = classify_event(title, summary, has_symbol_match=bool(matches))
        is_duplicate, duplicate_of, duplicate_reason, dedupe_info = self._dedupe_decision(
            title=title,
            summary=summary,
            category=classification["category"],
            published_at=published_dt,
            provider_id=provider_id,
            matches=matches,
            title_key=title_key,
            url_key=url_key,
            event_id=event_id,
            observed_at=observed_at,
        )
        if matches:
            relevance = max(float(match["confidence"]) for match in matches)
        else:
            relevance = 0.50 if classification["scope"] == "sector" else 0.35
        review_required = any(bool(match.get("review_required")) for match in matches) or bool(
            match_result.get("guarded_mentions")
        )
        classification_core = {
            "ruleset": classification["ruleset"],
            "category": classification["category"],
            "sentiment": classification["sentiment"],
            "sentiment_score": classification["sentiment_score"],
            "materiality": classification["materiality"],
            "heuristic_confidence": classification["heuristic_confidence"],
            "scope": classification["scope"],
            "sectors": list(classification["sectors"]),
            "calibrated_probability": False,
        }
        matching_explanation = {
            "ruleset": match_result["ruleset"],
            "method": match_result["method"],
            "universe_size": match_result["universe_size"],
            "calibrated_probability": False,
            "note": match_result["note"],
            "guarded_mentions": list(match_result["guarded_mentions"]),
        }
        source_meta: dict[str, Any] = dict(item.source_meta or {})
        if provider is not None:
            source_meta.setdefault("attribution", provider.attribution)
            source_meta.setdefault("terms_url", provider.terms_url)
            source_meta.setdefault("provider_verified_at", provider.verified_at)
        else:
            source_meta.setdefault("attribution", source_name)
            source_meta.setdefault("import_source_label", source_name)
        payload: dict[str, Any] = {
            "event_id": event_id,
            "provider_id": provider_id,
            "source_name": source_name,
            "source_url": source_url,
            "external_id": external_id,
            "url": url,
            "title": title,
            "summary": summary,
            "published_at": iso_utc(published_dt),
            "published_at_raw": published_raw,
            "published_at_inferred": inferred,
            "published_at_clamped": clamped,
            "first_observed_at": observed_iso,
            "content_hash": content_hash,
            "url_key": url_key,
            "title_key": title_key,
            "duplicate_of": duplicate_of,
            "is_duplicate": is_duplicate,
            "duplicate_reason": duplicate_reason,
            "scope": classification["scope"],
            "category": classification["category"],
            "sentiment": classification["sentiment"],
            "sentiment_score": classification["sentiment_score"],
            "materiality": classification["materiality"],
            "relevance": round(float(relevance), 4),
            "heuristic_confidence": classification["heuristic_confidence"],
            "review_required": review_required,
            "primary_symbol": next((
                match["symbol"] for match in matches
                if match["explanation"]["relationship"] == "primary_subject"
            ), None),
            "sectors": list(classification["sectors"]),
            "classification": classification_core,
            "explanations": {
                "classification": classification["explanation"],
                "matching": matching_explanation,
                "dedupe": dedupe_info,
            },
            "source_meta": source_meta,
            "fetched_via": fetched_via,
        }
        payload["score"] = compute_scores(payload, as_of=observed_at, matches=matches)
        payload["ai"] = self._ai_assessment(
            payload,
            classification_core,
            ai_budget=ai_budget,
            is_duplicate=is_duplicate,
        )
        return self.journal.save_event(payload, matches, observed_at=observed_iso)

    @staticmethod
    def _count_action(result: Mapping[str, Any], counts: dict[str, int]) -> None:
        action = result.get("action")
        if action == "inserted":
            counts["inserted"] = counts.get("inserted", 0) + 1
            if result.get("is_duplicate"):
                counts["duplicate"] = counts.get("duplicate", 0) + 1
        elif action == "updated":
            counts["updated"] = counts.get("updated", 0) + 1
        else:
            counts["unchanged"] = counts.get("unchanged", 0) + 1

    # ----------------------------------------------------------- refresh
    def refresh(self, *, trigger: str = "dashboard") -> dict[str, Any]:
        started_dt = self._reference_now()
        remaining, _ = self._global_cooldown(started_dt)
        if remaining > 0:
            raise NewsCooldownError(
                remaining,
                f"News refresh is cooling down; try again in {remaining} second(s).",
            )
        if not self._refresh_lock.acquire(blocking=False):
            raise NewsConflictError("A news refresh is already in progress.")
        try:
            # Re-check inside the lock in case another refresh just completed.
            check_dt = self._reference_now()
            remaining, _ = self._global_cooldown(check_dt)
            if remaining > 0:
                raise NewsCooldownError(
                    remaining,
                    f"News refresh is cooling down; try again in {remaining} second(s).",
                )
            result = self._refresh_locked(trigger=trigger, reference=check_dt)
        finally:
            self._refresh_lock.release()
        # Evaluate dashboard alerts after stored events change; failures never
        # turn a completed refresh into an HTTP failure.
        finished_at = self._reference_now()
        result["alert_evaluation"] = self._evaluate_alerts_after_write(
            finished_at,
            providers=list(result["run"].get("providers") or []),
        )
        # Compute status after releasing the lock so ``in_progress`` reflects reality.
        result["status"] = self.status()
        return result

    def _refresh_locked(self, *, trigger: str, reference: datetime) -> dict[str, Any]:
        started_wall = time.perf_counter()
        started_iso = iso_utc(reference)
        run_id = "nr_" + secrets.token_hex(12)
        enabled_ids = tuple(self.settings.enabled_provider_ids)
        totals = {
            "fetched": 0, "inserted": 0, "updated": 0, "unchanged": 0,
            "duplicate": 0, "rejected": 0, "errors": 0,
        }
        rejected_details: list[dict[str, Any]] = []
        provider_reports: list[dict[str, Any]] = []
        ai_budget = {"remaining": int(self.settings.ai_max_items_per_refresh)}

        for provider_id in enabled_ids:
            provider = BUILTIN_BY_ID.get(provider_id)
            if provider is None:
                continue
            report: dict[str, Any] = {
                "provider_id": provider.provider_id,
                "name": provider.name,
                "source_name": provider.source_name,
                "status": "ok",
                "status_code": None,
                "error_code": None,
                "error": None,
                "item_count": 0,
                "inserted": 0,
                "updated": 0,
                "unchanged": 0,
                "duplicate": 0,
                "rejected": 0,
                "rejected_total": 0,
                "truncated": 0,
                "next_allowed_at": None,
                "retry_after_seconds": None,
                "duration_ms": 0,
                "not_modified": False,
            }
            provider_started = time.perf_counter()
            state = self.journal.provider_state(provider.provider_id)
            if state and state.get("next_allowed_at"):
                try:
                    provider_allowed = parse_stored_utc(state["next_allowed_at"])
                except (TypeError, ValueError):
                    provider_allowed = reference
                if reference < provider_allowed:
                    wait = max(1, math.ceil((provider_allowed - reference).total_seconds()))
                    report.update({
                        "status": "skipped_cooldown",
                        "next_allowed_at": iso_utc(provider_allowed),
                        "retry_after_seconds": wait,
                        "duration_ms": int((time.perf_counter() - provider_started) * 1000),
                    })
                    provider_reports.append(report)
                    continue
            try:
                fetch = self.fetcher.fetch(
                    provider,
                    etag=state.get("etag") if state else None,
                    last_modified=state.get("last_modified") if state else None,
                )
            except ProviderFetchError as exc:
                failures_before = int(state.get("consecutive_failures") or 0) if state else 0
                failures_after = failures_before + 1
                backoff = min(
                    PROVIDER_BACKOFF_MAX_SECONDS,
                    max(PROVIDER_BACKOFF_MIN_SECONDS, provider.min_interval_seconds)
                    * (2 ** min(failures_before, 4)),
                )
                wait = (
                    int(exc.retry_after_seconds)
                    if exc.retry_after_seconds is not None
                    else backoff
                )
                wait = max(0, min(wait, 86_400))
                next_allowed = iso_utc(self._reference_now() + timedelta(seconds=wait))
                self.journal.record_provider_failure(
                    provider.provider_id,
                    at=iso_utc(self._reference_now()),
                    status_code=exc.status_code,
                    error=clean_label(exc.message, max_length=200, fallback=exc.code),
                    next_allowed_at=next_allowed,
                    run_id=run_id,
                )
                totals["errors"] += 1
                report.update({
                    "status": "error",
                    "status_code": exc.status_code,
                    "error_code": exc.code,
                    "error": clean_label(exc.message, max_length=200, fallback=exc.code),
                    "next_allowed_at": next_allowed,
                    "retry_after_seconds": wait,
                    "duration_ms": int((time.perf_counter() - provider_started) * 1000),
                })
                provider_reports.append(report)
                continue
            except Exception:
                logger.exception("Unexpected news provider failure for %s", provider.provider_id)
                failures_before = int(state.get("consecutive_failures") or 0) if state else 0
                backoff = min(
                    PROVIDER_BACKOFF_MAX_SECONDS,
                    max(PROVIDER_BACKOFF_MIN_SECONDS, provider.min_interval_seconds)
                    * (2 ** min(failures_before, 4)),
                )
                next_allowed = iso_utc(self._reference_now() + timedelta(seconds=backoff))
                self.journal.record_provider_failure(
                    provider.provider_id,
                    at=iso_utc(self._reference_now()),
                    status_code=None,
                    error="Unexpected provider fetch error.",
                    next_allowed_at=next_allowed,
                    run_id=run_id,
                )
                totals["errors"] += 1
                report.update({
                    "status": "error",
                    "error_code": "unexpected_fetch_error",
                    "error": "Unexpected provider fetch error.",
                    "next_allowed_at": next_allowed,
                    "retry_after_seconds": backoff,
                    "duration_ms": int((time.perf_counter() - provider_started) * 1000),
                })
                provider_reports.append(report)
                continue

            received_at = fetch.received_at or self._reference_now()
            next_allowed = iso_utc(received_at + timedelta(seconds=int(provider.min_interval_seconds)))
            report["received_at"] = iso_utc(received_at)
            if fetch.not_modified:
                self.journal.record_provider_success(
                    provider.provider_id,
                    at=iso_utc(self._reference_now()),
                    http_status=fetch.status_code,
                    etag=fetch.etag,
                    last_modified=fetch.last_modified,
                    next_allowed_at=next_allowed,
                    item_count=0,
                    rejected_count=0,
                    truncated_count=0,
                    run_id=run_id,
                    preserve_cache_headers=True,
                )
                report.update({
                    "status": "not_modified",
                    "status_code": fetch.status_code,
                    "not_modified": True,
                    "next_allowed_at": next_allowed,
                    "duration_ms": int((time.perf_counter() - provider_started) * 1000),
                })
                provider_reports.append(report)
                continue

            report.update({
                "status": "ok",
                "status_code": fetch.status_code,
                "item_count": len(fetch.items),
                "truncated": fetch.truncated_count,
                "rejected_total": fetch.rejected_count,
                "next_allowed_at": next_allowed,
            })
            totals["fetched"] += len(fetch.items)
            totals["rejected"] += fetch.rejected_count
            local_counts = {"inserted": 0, "updated": 0, "unchanged": 0, "duplicate": 0}
            for item in fetch.items:
                try:
                    result = self._ingest_item(
                        item,
                        observed_at=received_at,
                        fetched_via="provider",
                        ai_budget=ai_budget,
                        provider=provider,
                    )
                except ValueError as exc:
                    totals["rejected"] += 1
                    report["rejected"] += 1
                    if len(rejected_details) < MAX_REJECTED_DETAILS:
                        rejected_details.append({
                            "provider_id": provider.provider_id,
                            "reason": clean_label(str(exc), max_length=120, fallback="invalid_item"),
                        })
                    continue
                except Exception:
                    logger.exception("News item ingest failed for provider %s", provider.provider_id)
                    totals["errors"] += 1
                    if len(rejected_details) < MAX_REJECTED_DETAILS:
                        rejected_details.append({
                            "provider_id": provider.provider_id,
                            "reason": "processing_error",
                        })
                    continue
                self._count_action(result, local_counts)
                self._count_action(result, totals)
            report.update(local_counts)
            self.journal.record_provider_success(
                provider.provider_id,
                at=iso_utc(self._reference_now()),
                http_status=fetch.status_code,
                etag=fetch.etag,
                last_modified=fetch.last_modified,
                next_allowed_at=next_allowed,
                item_count=len(fetch.items),
                rejected_count=fetch.rejected_count + report["rejected"],
                truncated_count=fetch.truncated_count,
                run_id=run_id,
            )
            report["duration_ms"] = int((time.perf_counter() - provider_started) * 1000)
            provider_reports.append(report)

        cutoff = reference - timedelta(days=self.settings.retention_days)
        pruned = self.journal.prune_events(cutoff_iso=iso_utc(cutoff))

        attempted = sum(
            1 for report in provider_reports
            if report["status"] in ("ok", "not_modified", "error")
        )
        successes = sum(
            1 for report in provider_reports
            if report["status"] in ("ok", "not_modified")
        )
        skipped = sum(
            1 for report in provider_reports if report["status"] == "skipped_cooldown"
        )
        if not enabled_ids:
            status = "no_providers"
        elif totals["errors"] == 0:
            status = "ok" if attempted > 0 else ("cooldown" if skipped > 0 else "ok")
        elif successes > 0 or (totals["inserted"] + totals["updated"] + totals["unchanged"]) > 0:
            status = "partial"
        else:
            status = "error"
        finished_dt = self._reference_now()
        run = {
            "run_id": run_id,
            "started_at": started_iso,
            "finished_at": iso_utc(finished_dt),
            "trigger": clean_label(trigger, max_length=40, fallback="dashboard"),
            "status": status,
            "providers": provider_reports,
            "fetched_count": totals["fetched"],
            "inserted_count": totals["inserted"],
            "updated_count": totals["updated"],
            "unchanged_count": totals["unchanged"],
            "duplicate_count": totals["duplicate"],
            "rejected_count": totals["rejected"],
            "error_count": totals["errors"],
            "summary": {
                "enabled_provider_ids": list(enabled_ids),
                "providers_attempted": attempted,
                "providers_skipped_cooldown": skipped,
                "pruned_events": pruned,
                "rejected_details": rejected_details,
                "duration_ms": int((time.perf_counter() - started_wall) * 1000),
                "duplicate_count_note": "New duplicate rows stored; duplicate revisions increment updated_count.",
                "ai_budget_remaining": ai_budget["remaining"],
                "ruleset": RULESET_VERSION,
                "score_method": SCORE_METHOD,
            },
        }
        self.journal.record_ingest_run(run)
        return {"run": run}

    # ----------------------------------------------------------- imports
    @staticmethod
    def _parse_csv(text: str) -> list[Any]:
        try:
            reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")))
            if not reader.fieldnames:
                raise ValueError("Import CSV has no header row.")
            records: list[Any] = []
            for row in reader:
                if row is None:
                    continue
                if None in row and any(str(value or "").strip() for value in row.get(None) or []):
                    raise ValueError("Import CSV row has more columns than the header.")
                if not any(str(value or "").strip() for value in row.values() if value is not None):
                    continue
                records.append(row)
            return records
        except csv.Error:
            raise ValueError("Import CSV is malformed.") from None

    def _extract_import_records(self, payload: Mapping[str, Any]) -> tuple[list[Any], str, str]:
        if "records" in payload:
            records = payload.get("records")
            if not isinstance(records, list):
                raise ValueError("Import 'records' must be a JSON array of objects.")
            return records, "json", canonical_json_sha256(records)
        if "csv" in payload:
            csv_text = payload.get("csv")
            if not isinstance(csv_text, str):
                raise ValueError("Import 'csv' must be a string.")
            return self._parse_csv(csv_text), "csv", content_sha256(csv_text)
        if "content" in payload:
            content = payload.get("content")
            requested_format = str(payload.get("format") or "").strip().lower()
            if isinstance(content, list):
                return content, "json", canonical_json_sha256(content)
            if not isinstance(content, str):
                raise ValueError("Import 'content' must be a string or JSON array.")
            if requested_format and requested_format not in ("json", "csv"):
                raise ValueError("Import 'format' must be 'json' or 'csv'.")
            fmt = requested_format
            if not fmt:
                fmt = "json" if content.lstrip()[:1] in ("[", "{") else "csv"
            if fmt == "json":
                try:
                    parsed = json.loads(content)
                except ValueError:
                    raise ValueError("Import JSON content could not be parsed.") from None
                if isinstance(parsed, Mapping) and isinstance(parsed.get("records"), list):
                    parsed = parsed["records"]
                if not isinstance(parsed, list):
                    raise ValueError("Import JSON content must be an array of objects.")
                return parsed, "json", content_sha256(content)
            return self._parse_csv(content), "csv", content_sha256(content)
        raise ValueError("Provide import 'records', 'csv' or 'content'.")

    def _import_item(
        self,
        record: Any,
        *,
        source_label: str,
        observed_at: datetime,
    ) -> NewsItem:
        if not isinstance(record, Mapping):
            raise ValueError("record_not_object")
        normalized: dict[str, Any] = {}
        for key, value in record.items():
            if key is None:
                continue
            normalized[str(key).strip().lower()] = value
        title = clean_title(normalized.get("title"))
        if not title:
            raise ValueError("missing_title")
        raw_url = str(normalized.get("url") or "").strip()
        url = ""
        if raw_url:
            url = normalize_url(raw_url)
            if not url:
                raise ValueError("invalid_url")
        raw_published = str(
            normalized.get("published_at") or normalized.get("published") or ""
        ).strip()
        published = None
        if raw_published:
            published = parse_published_at(raw_published, default_tz=IST)
            if published is None:
                raise ValueError("invalid_published_at")
        source_name = clean_label(
            normalized.get("source_name") or normalized.get("source") or source_label,
            max_length=160,
            fallback=source_label,
        )
        raw_source_url = str(normalized.get("source_url") or "").strip()
        source_url = normalize_url(raw_source_url) if raw_source_url else ""
        external_id = clean_label(
            normalized.get("external_id") or normalized.get("id") or "",
            max_length=512,
        )
        return NewsItem(
            provider_id=IMPORT_PROVIDER_ID,
            source_name=source_name,
            source_url=source_url,
            external_id=external_id,
            url=url,
            title=title,
            summary=clean_summary(normalized.get("summary") or normalized.get("description") or ""),
            published_at=published,
            published_at_raw=clean_label(raw_published, max_length=120),
            source_meta={"import_source_label": source_label},
        )

    def import_records(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Import payload must be a JSON object.")
        if payload.get("authorized") is not True:
            raise NewsAuthorizationError(
                "News import requires explicit operator authorization: set authorized=true."
            )
        source_label = clean_label(payload.get("source_label"), max_length=160)
        if not source_label:
            raise ValueError("source_label is required for authorized imports.")
        authorization_note = clean_label(payload.get("authorization_note"), max_length=500)
        if not authorization_note:
            raise ValueError("authorization_note is required for authorized imports.")
        records, fmt, content_hash = self._extract_import_records(payload)
        if len(records) > MAX_IMPORT_RECORDS:
            raise ValueError(f"Import is limited to {MAX_IMPORT_RECORDS} records per request.")
        if not records:
            raise ValueError("Import contains no records.")
        now = self._reference_now()
        imported_iso = iso_utc(now)
        import_id = "ni_" + secrets.token_hex(12)
        counts = {"inserted": 0, "updated": 0, "unchanged": 0, "duplicate": 0}
        rejected = 0
        rejected_details: list[dict[str, Any]] = []
        ai_budget = {"remaining": int(self.settings.ai_max_items_per_refresh)}
        for index, record in enumerate(records):
            try:
                item = self._import_item(record, source_label=source_label, observed_at=now)
                result = self._ingest_item(
                    item,
                    observed_at=now,
                    fetched_via="import",
                    ai_budget=ai_budget,
                    provider=None,
                )
            except ValueError as exc:
                rejected += 1
                if len(rejected_details) < MAX_REJECTED_DETAILS:
                    rejected_details.append({
                        "row": index,
                        "reason": clean_label(str(exc), max_length=120, fallback="invalid_record"),
                    })
                continue
            except Exception:
                logger.exception("Authorized news import row failed")
                rejected += 1
                if len(rejected_details) < MAX_REJECTED_DETAILS:
                    rejected_details.append({"row": index, "reason": "processing_error"})
                continue
            self._count_action(result, counts)
        accepted = counts["inserted"] + counts["updated"] + counts["unchanged"]
        summary = {
            "inserted": counts["inserted"],
            "updated": counts["updated"],
            "unchanged": counts["unchanged"],
            "duplicate": counts["duplicate"],
            "rejected": rejected,
            "rejected_details": rejected_details,
            "first_observed_at": imported_iso,
            "authorization_acknowledged": True,
            "note": "Imported rows use import time as first_observed_at for look-ahead-safe research.",
        }
        audit = {
            "import_id": import_id,
            "imported_at": imported_iso,
            "source_label": source_label,
            "authorization_note": authorization_note,
            "format": fmt,
            "content_sha256": content_hash,
            "submitted_count": len(records),
            "accepted_count": accepted,
            "duplicate_count": counts["duplicate"],
            "rejected_count": rejected,
            "summary": summary,
        }
        self.journal.record_import(audit)
        alert_evaluation = self._evaluate_alerts_after_write(now)
        return {
            "import": audit,
            "counts": self.journal.counts(now_iso=imported_iso),
            "score_method": SCORE_METHOD,
            "calibrated_probability": False,
            "disclosures": list(DISCLOSURES),
            "alert_evaluation": alert_evaluation,
        }

    # ----------------------------------------------------------- reads
    def status(self) -> dict[str, Any]:
        now = self._reference_now()
        now_iso = iso_utc(now)
        states = self.journal.provider_states()
        enabled_ids = set(self.settings.enabled_provider_ids)
        providers: list[dict[str, Any]] = []
        for provider in BUILTIN_PROVIDERS:
            enabled = provider.provider_id in enabled_ids
            state = states.get(provider.provider_id) or {}
            next_allowed_at = state.get("next_allowed_at")
            provider_remaining = 0
            if next_allowed_at:
                try:
                    remaining_delta = parse_stored_utc(next_allowed_at) - now
                    provider_remaining = max(0, math.ceil(remaining_delta.total_seconds()))
                except (TypeError, ValueError):
                    provider_remaining = 0
            failures = int(state.get("consecutive_failures") or 0)
            if not enabled:
                health = "disabled"
            elif not state:
                health = "idle"
            elif failures > 0:
                health = "backoff" if provider_remaining > 0 else "error"
            elif state.get("last_success_at"):
                health = "healthy"
            elif provider_remaining > 0:
                health = "cooldown"
            else:
                health = "idle"
            providers.append({
                "provider_id": provider.provider_id,
                "name": provider.name,
                "source_name": provider.source_name,
                "url": provider.url,
                "attribution": provider.attribution,
                "terms_url": provider.terms_url,
                "verified_at": provider.verified_at,
                "verification_note": provider.verification_note,
                "min_interval_seconds": provider.min_interval_seconds,
                "max_items": provider.max_items,
                "enabled": enabled,
                "health": health,
                "last_attempt_at": state.get("last_attempt_at"),
                "last_success_at": state.get("last_success_at"),
                "last_error": state.get("last_error"),
                "last_status": state.get("last_status"),
                "next_allowed_at": next_allowed_at,
                "cooldown_remaining_seconds": provider_remaining,
                "consecutive_failures": failures,
                "last_item_count": int(state.get("last_item_count") or 0),
                "last_rejected_count": int(state.get("last_rejected_count") or 0),
                "last_truncated_count": int(state.get("last_truncated_count") or 0),
                "last_run_id": state.get("last_run_id"),
                "has_cached_validators": bool(state.get("etag") or state.get("last_modified")),
            })
        remaining, next_allowed = self._global_cooldown(now)
        latest_reports: dict[str, Any] = {}
        for report_type in REPORT_TYPES:
            stored = self.journal.list_reports(report_type=report_type, limit=1)
            latest_reports[report_type] = stored[0] if stored else None
        return {
            "generated_at": now_iso,
            "read_only": True,
            "triggers_provider_requests": False,
            "schema_version": self.journal.schema_version(),
            "ruleset": RULESET_VERSION,
            "score_method": SCORE_METHOD,
            "deterministic_only_capable": True,
            "calibrated_probability": False,
            "look_ahead_safe_research": True,
            "enabled_provider_ids": list(self.settings.enabled_provider_ids),
            "counts": self.journal.counts(now_iso=now_iso),
            "providers": providers,
            "cooldown": {
                "refresh_cooldown_seconds": self.settings.refresh_cooldown_seconds,
                "next_refresh_allowed_at": next_allowed or now_iso,
                "remaining_seconds": remaining,
                "in_progress": self._refresh_lock.locked(),
            },
            "last_run": self.journal.latest_ingest_run(),
            "recent_runs": self.journal.list_ingest_runs(limit=5),
            "last_import": (self.journal.list_imports(limit=1) or [None])[0],
            "recent_imports": self.journal.list_imports(limit=5),
            "settings": {
                "retention_days": self.settings.retention_days,
                "timeout_seconds": self.settings.timeout_seconds,
                "dedupe_near_window_days": self.settings.dedupe_near_window_days,
                "recency_half_life_hours": RECENCY_HALF_LIFE_HOURS,
                "ai_max_items_per_refresh": self.settings.ai_max_items_per_refresh,
                "provider_override_configured": bool(self.settings.enabled_provider_ids),
                "scheduler_poll_seconds": self.settings.scheduler_poll_seconds,
                "scheduler_lease_seconds": self.settings.scheduler_lease_seconds,
            },
            "catalog": _catalog(),
            "ai": self._ai_status(),
            "scheduler": self.scheduler.status(),
            "permissions": self.permissions(),
            "alerts": {
                "counts": self.journal.alert_counts(),
                "external_notifications": "disabled_dashboard_only",
            },
            "latest_reports": latest_reports,
            "integrations": {
                "trading_research_interface": "isolated_read_only_not_connected_to_strategy_or_paper",
                "external_notifications": "disabled_dashboard_only",
                "scheduled_live_collection_permission_gated": True,
            },
            "disclosures": list(DISCLOSURES),
            "integration": "research_context_only_not_connected_to_strategy_or_execution",
        }

    def feed(
        self,
        *,
        symbol: str | None = None,
        category: str | None = None,
        sentiment: str | None = None,
        provider_id: str | None = None,
        scope: str | None = None,
        include_duplicates: bool = False,
        since: str | None = None,
        until: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        now = self._reference_now()
        now_iso = iso_utc(now)
        normalized_symbol = None
        if symbol is not None and str(symbol).strip():
            normalized_symbol = normalize_symbol(symbol)
        normalized_category = None
        if category is not None and str(category).strip():
            normalized_category = str(category).strip().lower()
            if normalized_category not in CATEGORIES:
                raise ValueError(f"category must be one of: {', '.join(CATEGORIES)}.")
        normalized_sentiment = None
        if sentiment is not None and str(sentiment).strip():
            normalized_sentiment = str(sentiment).strip().lower()
            if normalized_sentiment not in SENTIMENTS:
                raise ValueError(f"sentiment must be one of: {', '.join(SENTIMENTS)}.")
        normalized_scope = None
        if scope is not None and str(scope).strip():
            normalized_scope = str(scope).strip().lower()
            if normalized_scope not in SCOPES:
                raise ValueError(f"scope must be one of: {', '.join(SCOPES)}.")
        normalized_provider = None
        if provider_id is not None and str(provider_id).strip():
            normalized_provider = clean_label(provider_id, max_length=80) or None
        since_iso = _parse_optional_timestamp(since, "since")
        until_iso = _parse_optional_timestamp(until, "until")
        if since_iso and until_iso and since_iso > until_iso:
            raise ValueError("since must be earlier than or equal to until.")
        bounded_limit = max(1, min(int(limit), 500))
        bounded_offset = max(0, int(offset))
        result = self.journal.query_events(
            symbol=normalized_symbol,
            category=normalized_category,
            sentiment=normalized_sentiment,
            provider_id=normalized_provider,
            scope=normalized_scope,
            include_duplicates=bool(include_duplicates),
            since=since_iso,
            until=until_iso,
            limit=bounded_limit,
            offset=bounded_offset,
        )
        events = [
            format_event(event, as_of=now, matches=event.get("matches") or [])
            for event in result["events"]
        ]
        return {
            "generated_at": now_iso,
            "as_of": now_iso,
            "filters": {
                "symbol": normalized_symbol,
                "category": normalized_category,
                "sentiment": normalized_sentiment,
                "provider_id": normalized_provider,
                "scope": normalized_scope,
                "include_duplicates": bool(include_duplicates),
                "since": since_iso,
                "until": until_iso,
            },
            "count": len(events),
            "total": int(result["total"]),
            "limit": bounded_limit,
            "offset": bounded_offset,
            "events": events,
            "catalog": _catalog(),
            "score_method": SCORE_METHOD,
            "calibrated_probability": False,
            "disclosures": list(DISCLOSURES),
        }

    def event_detail(self, event_id: str) -> dict[str, Any]:
        now = self._reference_now()
        now_iso = iso_utc(now)
        cleaned_id = clean_label(event_id, max_length=80)
        if not cleaned_id:
            raise ValueError("event_id is required.")
        event = self.journal.get_event(
            cleaned_id, include_duplicates=True, include_corrections=True
        )
        if event is None:
            raise NewsNotFound("News event was not found.")
        duplicates = list(event.get("duplicates") or [])
        corrections = list(event.get("corrections") or [])
        return {
            "generated_at": now_iso,
            "as_of": now_iso,
            "event": format_event(event, as_of=now, matches=event.get("matches") or []),
            "duplicates": duplicates,
            "corrections": corrections,
            "duplicate_count": len(duplicates),
            "correction_count": len(corrections),
            "score_method": SCORE_METHOD,
            "calibrated_probability": False,
            "disclosures": list(DISCLOSURES),
        }

    def summary(
        self,
        *,
        symbol: str | None = None,
        window_hours: float = 72.0,
        limit: int = 25,
    ) -> dict[str, Any]:
        now = self._reference_now()
        now_iso = iso_utc(now)
        window = float(window_hours)
        if not (1.0 <= window <= 720.0):
            raise ValueError("window_hours must be between 1 and 720.")
        window_start = now - timedelta(hours=window)
        events = self.journal.summary_candidates(
            as_of=now_iso,
            window_start=iso_utc(window_start),
            include_duplicates=False,
        )
        market = aggregate_market(events, as_of=now, window_hours=window)
        symbols_seen = sorted({
            str(match.get("symbol") or "")
            for event in events
            for match in event.get("matches") or []
            if match.get("symbol")
        })
        aggregates = [
            aggregate_events_for_symbol(events, item, as_of=now, window_hours=window)
            for item in symbols_seen
        ]
        aggregates.sort(
            key=lambda item: (-abs(float(item["net_signed_score"])), -int(item["event_count"]), item["symbol"])
        )
        bounded_limit = max(1, min(int(limit), 100))
        compact_symbols = [
            _compact_aggregate(item) for item in aggregates[:bounded_limit]
        ]
        conflicts = [
            {
                "symbol": item["symbol"],
                "net_signed_score": item["net_signed_score"],
                "positive_event_count": item["positive_event_count"],
                "negative_event_count": item["negative_event_count"],
                "conflicting_event_ids": item["conflicting_event_ids"],
            }
            for item in aggregates
            if item["conflict_detected"]
        ]
        focused = None
        if symbol is not None and str(symbol).strip():
            wanted = normalize_symbol(symbol)
            focused = _compact_aggregate(
                aggregate_events_for_symbol(events, wanted, as_of=now, window_hours=window)
            )
            focused["known_symbol"] = is_known_symbol(wanted)
        return {
            "generated_at": now_iso,
            "as_of": now_iso,
            "look_ahead_safe": True,
            "is_current_snapshot": True,
            "read_only": True,
            "triggers_provider_requests": False,
            "window_hours": window,
            "half_life_hours": RECENCY_HALF_LIFE_HOURS,
            "event_count": market["event_count"],
            "market": market,
            "symbols": compact_symbols,
            "total_symbols": len(aggregates),
            "conflicts": conflicts,
            "focus": focused,
            "known_symbols": sorted(known_symbols()),
            "score_method": SCORE_METHOD,
            "calibrated_probability": False,
            "disclosures": list(DISCLOSURES),
            "integration": "research_context_only_not_connected_to_strategy_or_execution",
        }

    # ----------------------------------------------------------- scheduler API
    def scheduler_status(self) -> dict[str, Any]:
        return self.scheduler.status()

    def scheduler_update_settings(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.scheduler.update_settings(payload)

    def scheduler_activate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.scheduler.activate(payload)

    def scheduler_pause(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.scheduler.pause(payload)

    def scheduler_resume(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.scheduler.resume(payload)

    def scheduler_disable(self, payload: Mapping[str, Any] | None = None) -> dict[str, Any]:
        return self.scheduler.disable(payload)

    def scheduler_tick(self) -> dict[str, Any]:
        return self.scheduler.tick()

    # ----------------------------------------------------------- alerts API
    def list_alerts(
        self,
        *,
        status: str | None = None,
        severity: str | None = None,
        alert_type: str | None = None,
        symbol: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        return self.alerts.list_alerts(
            status=status,
            severity=severity,
            alert_type=alert_type,
            symbol=symbol,
            limit=limit,
        )

    def alert_counts(self) -> dict[str, Any]:
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": True,
            "triggers_provider_requests": False,
            "counts": self.journal.alert_counts(),
            "preferences": self.alerts.preferences(),
            "external_notifications": "disabled_dashboard_only",
        }

    def update_alert_status(self, alert_id: str, status: str) -> dict[str, Any]:
        result = self.alerts.set_status(alert_id, status)
        result["generated_at"] = iso_utc(self._reference_now())
        result["read_only"] = False
        result["external_notifications"] = "disabled_dashboard_only"
        return result

    def alert_preferences(self) -> dict[str, Any]:
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": True,
            "preferences": self.alerts.preferences(),
            "external_notifications": "disabled_dashboard_only",
            "disclosure": (
                "Alerts are shown only in the authenticated local dashboard. No email, SMS, "
                "push, webhook or broker notification is sent; alerts never place orders."
            ),
        }

    def update_alert_preferences(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        preferences = self.alerts.update_preferences(payload)
        return {
            "generated_at": iso_utc(self._reference_now()),
            "read_only": False,
            "updated": True,
            "preferences": preferences,
            "external_notifications": "disabled_dashboard_only",
            "disclosure": (
                "Alerts are shown only in the authenticated local dashboard. No email, SMS, "
                "push, webhook or broker notification is sent; alerts never place orders."
            ),
        }

    def evaluate_alerts(self) -> dict[str, Any]:
        result = dict(self.alerts.evaluate())
        result["evaluated"] = True
        result["read_only"] = False
        result["external_notifications"] = "disabled_dashboard_only"
        return result

    # ----------------------------------------------------------- reports API
    def generate_report(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, Mapping):
            raise ValueError("Report request must be a JSON object.")
        allowed = {"report_type", "as_of", "window_hours"}
        unknown = [str(key) for key in payload if key not in allowed]
        if unknown:
            raise ValueError(f"Unknown report request field: {unknown[0]}.")
        report_type = str(payload.get("report_type") or "").strip().lower()
        if not report_type:
            raise ValueError("report_type is required (premarket, intraday or eod).")
        as_of = payload.get("as_of")
        if as_of is not None and not isinstance(as_of, str):
            raise ValueError("as_of must be an ISO-8601 timestamp with a UTC offset.")
        raw_window = payload.get("window_hours")
        window_hours = None
        if raw_window is not None:
            if isinstance(raw_window, bool) or not isinstance(raw_window, (int, float)):
                raise ValueError("window_hours must be a number.")
            window_hours = float(raw_window)
        report = self.reports.generate(
            report_type,
            as_of=as_of,
            trigger="manual",
            window_hours=window_hours,
        )
        report["read_only"] = False
        report["triggers_provider_requests"] = False
        return report

    def list_reports(
        self,
        *,
        report_type: str | None = None,
        session_date: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        return self.reports.list_reports(
            report_type=report_type,
            session_date=session_date,
            limit=limit,
        )

    def get_report(self, report_id: str) -> dict[str, Any]:
        report = self.reports.get_report(report_id)
        if report is None:
            raise NewsNotFound("News report was not found.")
        return report

    def latest_report(self, *, report_type: str | None = None) -> dict[str, Any]:
        normalized_type = None
        if report_type is not None and str(report_type).strip():
            normalized_type = str(report_type).strip().lower()
            if normalized_type not in REPORT_TYPES:
                raise ValueError(f"report_type must be one of: {', '.join(REPORT_TYPES)}.")
        stored = self.journal.list_reports(report_type=normalized_type, limit=1)
        if not stored:
            raise NewsNotFound("News report was not found.")
        return self.get_report(str(stored[0]["report_id"]))

    # ----------------------------------------------------------- quality API
    def quality_queue(
        self,
        *,
        labeler: str,
        limit: int = 20,
        include_duplicates: bool = False,
    ) -> dict[str, Any]:
        return self.quality.queue(
            labeler=labeler,
            limit=limit,
            include_duplicates=include_duplicates,
        )

    def submit_quality_label(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        result = dict(self.quality.submit_label(payload))
        result["read_only"] = False
        return result

    def quality_evaluation(self) -> dict[str, Any]:
        return self.quality.evaluation()

    def quality_labels(self, *, limit: int = 100) -> dict[str, Any]:
        return self.quality.list_labels(limit=limit)

    # ----------------------------------------------------------- trading research API
    def trading_research_context(
        self,
        symbol: str,
        *,
        decision_time: str,
        phase: str = "pre_entry",
        window_hours: float | None = None,
        pre_entry_hours: float | None = None,
        during_position_hours: float | None = None,
        pre_exit_hours: float | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        return self.trading_research.decision_context(
            symbol,
            decision_time=decision_time,
            phase=phase,
            window_hours=window_hours,
            pre_entry_hours=pre_entry_hours,
            during_position_hours=during_position_hours,
            pre_exit_hours=pre_exit_hours,
            limit=limit,
        )
