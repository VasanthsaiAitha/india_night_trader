"""Offline tests for news orchestration, provider state, imports, feed and summary."""

from __future__ import annotations

import csv
import io
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from backend.news.ai import NullAnalyzer
from backend.news.config import NewsSettings
from backend.news.providers import FetchResult, ProviderFetchError
from backend.news.service import (
    IMPORT_PROVIDER_ID,
    MAX_IMPORT_RECORDS,
    NewsAuthorizationError,
    NewsConflictError,
    NewsCooldownError,
    NewsNotFound,
    NewsService,
)
from backend.persistence.news_journal import NewsJournal
from tests.news_helpers import (
    BASE_NOW,
    FakeFetcher,
    MutableClock,
    fetch_result,
    make_item,
)

UTC = BASE_NOW.tzinfo


class FakeAnalyzer:
    enabled = True
    provider = "fake_local_analyzer"
    model = "fake-model"

    def __init__(self):
        self.calls = []

    def status(self):
        return {
            "enabled": True,
            "provider": self.provider,
            "model": self.model,
            "default_policy": "deterministic_only",
            "deterministic_fallback": True,
            "applied_to_scores": False,
            "loopback_only": True,
            "live_verified": False,
        }

    def analyze(self, article, deterministic):
        self.calls.append({"article": dict(article), "deterministic": dict(deterministic)})
        return {
            "enabled": True,
            "attempted": True,
            "accepted": True,
            "applied_to_scores": False,
            "provider": self.provider,
            "model": self.model,
            "assessment": {
                "category": "general",
                "sentiment": "neutral",
                "materiality": 0.11,
                "rationale": "Mock supplemental assessment.",
            },
            "error": None,
            "fallback": "deterministic_heuristics",
            "note": "Mock analyzer; deterministic fields remain authoritative.",
            "deterministic_fields_unchanged": True,
        }


class NewsServiceTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db_path = self.root / "news" / "news.sqlite3"

    def make_service(
        self,
        *,
        providers=("et_markets",),
        clock=None,
        fetcher=None,
        analyzer=None,
        cooldown=60,
        ai_max=8,
        dedupe_days=14,
        ai_enabled=None,
        ai_url="http://127.0.0.1:11434/api/generate",
        ai_model="",
    ):
        journal = NewsJournal(self.db_path)
        clock = clock or MutableClock()
        settings = NewsSettings(
            db_path=self.db_path,
            enabled_provider_ids=tuple(providers),
            refresh_cooldown_seconds=cooldown,
            retention_days=120,
            ai_enabled=bool(ai_enabled if ai_enabled is not None else analyzer is not None),
            ai_url=ai_url,
            ai_model=ai_model,
            ai_max_items_per_refresh=ai_max,
            dedupe_near_window_days=dedupe_days,
        )
        service = NewsService(
            journal,
            settings,
            fetcher=fetcher or FakeFetcher(),
            analyzer=analyzer,
            now_fn=clock,
        )
        return service, journal, clock


class RefreshIngestionTests(NewsServiceTestCase):
    def test_refresh_ingests_matches_classifies_and_exposes_status(self):
        creation = BASE_NOW - timedelta(hours=1)
        items = [
            make_item(
                external_id="item-a",
                url="https://example.com/news/item-a?utm_source=rss",
                title="Reliance Industries shares jump 5% after strong Q3 results",
                summary="<p>Net profit rises 12% to Rs 5,000 crore; company beats estimates.</p>",
                published_at=creation + timedelta(minutes=5),
                published_at_raw="Mon, 28 Dec 2026 20:35:00 +0530",
            ),
            make_item(
                external_id="item-b",
                url="https://example.com/news/item-b",
                title="TCS wins large order from global bank",
                summary="Contract worth Rs 1,200 crore.",
                published_at=creation + timedelta(minutes=10),
            ),
            make_item(
                external_id="item-c",
                url="https://example.com/news/item-c",
                title="Sensex closes higher as Nifty rallies",
                summary="Market commentary after the closing bell.",
                published_at=creation + timedelta(minutes=15),
            ),
            make_item(
                external_id="item-d",
                url="https://example.com/news/item-d",
                title="   ",
                summary="Title becomes empty after sanitization.",
                published_at=creation + timedelta(minutes=20),
            ),
        ]
        fetcher = FakeFetcher({"et_markets": fetch_result(items, etag='"v1"')})
        service, journal, _clock = self.make_service(fetcher=fetcher)

        response = service.refresh(trigger="dashboard")
        run = response["run"]
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["trigger"], "dashboard")
        self.assertEqual(run["fetched_count"], 4)
        self.assertEqual(run["inserted_count"], 3)
        self.assertEqual(run["updated_count"], 0)
        self.assertEqual(run["unchanged_count"], 0)
        self.assertEqual(run["duplicate_count"], 0)
        self.assertEqual(run["rejected_count"], 1)
        self.assertEqual(run["error_count"], 0)
        self.assertEqual(run["providers"][0]["status"], "ok")
        self.assertEqual(run["providers"][0]["item_count"], 4)
        self.assertEqual(run["providers"][0]["rejected"], 1)
        self.assertEqual(run["summary"]["enabled_provider_ids"], ["et_markets"])
        self.assertEqual(run["summary"]["ruleset"], "news-rules-v1")
        self.assertEqual(run["summary"]["score_method"], "deterministic_heuristic_v1")
        self.assertEqual(run["summary"]["rejected_details"][0]["reason"], "missing_title")

        status = response["status"]
        self.assertTrue(status["read_only"])
        self.assertTrue(status["triggers_provider_requests"] is False)
        self.assertFalse(status["calibrated_probability"])
        self.assertTrue(status["deterministic_only_capable"])
        self.assertTrue(status["look_ahead_safe_research"])
        self.assertEqual(status["integration"], "research_context_only_not_connected_to_strategy_or_execution")
        self.assertEqual(status["schema_version"], journal.schema_version())
        self.assertEqual(status["counts"]["events"], 3)
        self.assertEqual(status["counts"]["primary_events"], 3)
        self.assertEqual(status["counts"]["matched_primary_events"], 2)
        self.assertEqual(status["counts"]["symbols_matched"], 2)
        self.assertEqual(status["last_run"]["run_id"], run["run_id"])
        self.assertEqual(len(status["recent_runs"]), 1)
        self.assertEqual(status["enabled_provider_ids"], ["et_markets"])
        self.assertFalse(status["cooldown"]["in_progress"])
        self.assertTrue(status["cooldown"]["remaining_seconds"] > 0)
        self.assertEqual(status["ai"]["enabled"], False)
        self.assertEqual(status["ai"]["provider"], "null")
        self.assertEqual(status["catalog"]["categories"][0], "earnings")
        self.assertEqual(len(status["catalog"]["sentiments"]), 4)
        self.assertTrue(status["disclosures"])

        provider = next(item for item in status["providers"] if item["provider_id"] == "et_markets")
        self.assertTrue(provider["enabled"])
        self.assertEqual(provider["health"], "healthy")
        self.assertEqual(provider["last_status"], 200)
        self.assertEqual(provider["last_item_count"], 4)
        self.assertEqual(provider["last_rejected_count"], 1)
        self.assertEqual(provider["consecutive_failures"], 0)
        self.assertTrue(provider["has_cached_validators"])
        self.assertEqual(provider["last_run_id"], run["run_id"])
        disabled = [item for item in status["providers"] if item["provider_id"] != "et_markets"]
        self.assertTrue(disabled)
        self.assertTrue(all(item["enabled"] is False and item["health"] == "disabled" for item in disabled))

        feed = service.feed()
        self.assertEqual(feed["total"], 3)
        self.assertEqual(feed["count"], 3)
        self.assertEqual(feed["score_method"], "deterministic_heuristic_v1")
        self.assertFalse(feed["calibrated_probability"])
        self.assertEqual(feed["catalog"], status["catalog"])
        events = {event["title"]: event for event in feed["events"]}
        reliance = events["Reliance Industries shares jump 5% after strong Q3 results"]
        self.assertEqual(reliance["provider_id"], "et_markets")
        self.assertEqual(reliance["source_name"], "Economic Times")
        self.assertEqual(reliance["url"], "https://example.com/news/item-a")
        self.assertEqual(reliance["fetched_via"], "provider")
        self.assertEqual(reliance["primary_symbol"], "RELIANCE")
        self.assertEqual(reliance["category"], "earnings")
        self.assertEqual(reliance["sentiment"], "positive")
        self.assertEqual(reliance["scope"], "company")
        self.assertEqual(reliance["symbols"][0]["symbol"], "RELIANCE")
        self.assertEqual(reliance["symbols"][0]["confidence"], 0.92)
        self.assertFalse(reliance["calibrated_probability"])
        self.assertIn("not a probability", reliance["symbols"][0]["confidence_basis"])
        self.assertIn("attribution", reliance["source_meta"])
        self.assertIn("Economic Times", reliance["source_meta"]["attribution"])
        self.assertEqual(reliance["source_meta"]["provider_verified_at"], "2026-12-28")
        self.assertEqual(reliance["explanations"]["classification"]["ruleset"], "news-rules-v1")
        self.assertEqual(reliance["explanations"]["matching"]["universe_size"] >= 75, True)
        self.assertEqual(reliance["scores"]["event"]["visibility"], "visible")
        self.assertGreater(reliance["scores"]["event"]["signed_score"], 0)
        self.assertGreater(reliance["scores"]["symbols"][0]["signed_score"], 0)
        self.assertFalse(reliance["scores"]["calibrated_probability"])
        self.assertEqual(reliance["ai"]["enabled"], False)
        self.assertEqual(reliance["ai"]["fallback"], "deterministic_heuristics")
        self.assertIn("news intelligence is research context only", feed["disclosures"][0].lower())

        tcs = events["TCS wins large order from global bank"]
        self.assertEqual(tcs["category"], "orders_contracts")
        self.assertEqual(tcs["primary_symbol"], "TCS")

        market = events["Sensex closes higher as Nifty rallies"]
        self.assertEqual(market["scope"], "market")
        self.assertEqual(market["symbols"], [])
        self.assertEqual(market["relevance"], 0.35)
        self.assertEqual(fetcher.calls[0]["etag"], None)
        self.assertEqual(fetcher.calls[0]["last_modified"], None)

    def test_cooldown_provider_skip_and_all_skipped_run(self):
        start = BASE_NOW
        fetcher = FakeFetcher({
            "et_markets": fetch_result([
                make_item(external_id="et-1", url="https://example.com/et-1", published_at=start - timedelta(minutes=10))
            ]),
            "mint_markets": fetch_result([
                make_item(
                    provider_id="mint_markets",
                    source_name="Mint",
                    source_url="https://example.com/mint-rss",
                    external_id="mint-1",
                    url="https://example.com/mint-1",
                    title="Infosys shares fall after weak guidance",
                    published_at=start - timedelta(minutes=10),
                )
            ]),
        })
        service, _journal, clock = self.make_service(
            providers=("et_markets", "mint_markets"), fetcher=fetcher, cooldown=60
        )
        first = service.refresh()
        self.assertEqual(first["run"]["status"], "ok")
        self.assertEqual(first["run"]["inserted_count"], 2)
        self.assertEqual(len(fetcher.calls), 2)
        readiness = {item["provider_id"]: item["next_allowed_at"] for item in first["run"]["providers"]}
        self.assertEqual(readiness["et_markets"], "2026-12-28T16:05:00+00:00")
        self.assertEqual(readiness["mint_markets"], "2026-12-28T16:03:00+00:00")

        with self.assertRaises(NewsCooldownError) as caught:
            service.refresh()
        self.assertEqual(caught.exception.retry_after_seconds, 60)
        self.assertIn("cooling down", caught.exception.message)
        self.assertEqual(len(fetcher.calls), 2)

        # Pass the global cooldown but remain inside both provider intervals.
        clock.advance(seconds=61)
        skipped = service.refresh()
        self.assertEqual(skipped["run"]["status"], "cooldown")
        self.assertEqual(skipped["run"]["fetched_count"], 0)
        self.assertEqual(
            [item["status"] for item in skipped["run"]["providers"]],
            ["skipped_cooldown", "skipped_cooldown"],
        )
        self.assertTrue(all(item["retry_after_seconds"] > 0 for item in skipped["run"]["providers"]))
        self.assertFalse(any(item["status"] == "ok" for item in skipped["run"]["providers"]))
        self.assertEqual(len(fetcher.calls), 2)
        # An all-skipped run must not start a new global cooldown.
        clock.advance(seconds=5)
        again = service.refresh()
        self.assertEqual(again["run"]["status"], "cooldown")
        self.assertEqual(len(fetcher.calls), 2)

        # Once provider cooldowns expire, items are unchanged on refetch.
        clock.now = start + timedelta(seconds=301)
        refetched = service.refresh()
        self.assertEqual(refetched["run"]["status"], "ok")
        self.assertEqual(refetched["run"]["unchanged_count"], 2)
        self.assertEqual(refetched["run"]["inserted_count"], 0)
        self.assertEqual(len(fetcher.calls), 4)
        self.assertEqual(fetcher.calls[2]["etag"], None)

    def test_provider_failure_backoff_retry_after_and_cache_preservation(self):
        etag = '"feed-v1"'
        last_modified = "Mon, 28 Dec 2026 15:00:00 GMT"
        fetcher = FakeFetcher({
            "et_markets": ProviderFetchError(
                "rate_limited", "Provider asked to slow down.", status_code=429, retry_after_seconds=120
            )
        })
        service, journal, clock = self.make_service(fetcher=fetcher, cooldown=0)

        failed = service.refresh()
        run = failed["run"]
        self.assertEqual(run["status"], "error")
        self.assertEqual(run["error_count"], 1)
        report = run["providers"][0]
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["status_code"], 429)
        self.assertEqual(report["error_code"], "rate_limited")
        self.assertEqual(report["retry_after_seconds"], 120)
        self.assertEqual(report["next_allowed_at"], "2026-12-28T16:02:00+00:00")
        state = failed["status"]["providers"][0]
        self.assertEqual(state["health"], "backoff")
        self.assertEqual(state["consecutive_failures"], 1)
        self.assertEqual(state["last_error"], "Provider asked to slow down.")
        self.assertEqual(state["last_status"], 429)
        self.assertEqual(state["cooldown_remaining_seconds"], 120)

        clock.advance(seconds=60)
        cooled = service.refresh()
        self.assertEqual(cooled["run"]["status"], "cooldown")
        self.assertEqual(cooled["run"]["providers"][0]["status"], "skipped_cooldown")
        self.assertEqual(cooled["run"]["providers"][0]["retry_after_seconds"], 60)
        self.assertEqual(len(fetcher.calls), 1)
        self.assertEqual(cooled["status"]["providers"][0]["health"], "backoff")

        clock.now = BASE_NOW + timedelta(seconds=120)
        fetcher.payloads["et_markets"] = FetchResult(
            items=[
                make_item(
                    external_id="et-1",
                    url="https://example.com/et-1",
                    published_at=BASE_NOW - timedelta(minutes=5),
                )
            ],
            etag=etag,
            last_modified=last_modified,
            status_code=200,
        )
        recovered = service.refresh()
        self.assertEqual(recovered["run"]["status"], "ok")
        self.assertEqual(recovered["run"]["inserted_count"], 1)
        self.assertEqual(fetcher.calls[-1]["etag"], None)
        provider_state = recovered["status"]["providers"][0]
        self.assertEqual(provider_state["health"], "healthy")
        self.assertEqual(provider_state["consecutive_failures"], 0)
        self.assertIsNone(provider_state["last_error"])
        self.assertEqual(provider_state["last_status"], 200)
        self.assertTrue(provider_state["has_cached_validators"])

        # 304 Not Modified preserves cached validators and counts as success.
        clock.advance(seconds=301)
        fetcher.payloads["et_markets"] = FetchResult(
            items=[], not_modified=True, status_code=304, etag=None, last_modified=None
        )
        not_modified = service.refresh()
        self.assertEqual(not_modified["run"]["status"], "ok")
        self.assertEqual(not_modified["run"]["providers"][0]["status"], "not_modified")
        self.assertTrue(not_modified["run"]["providers"][0]["not_modified"])
        self.assertEqual(fetcher.calls[-1]["etag"], etag)
        self.assertEqual(fetcher.calls[-1]["last_modified"], last_modified)
        provider_state = not_modified["status"]["providers"][0]
        self.assertEqual(provider_state["health"], "healthy")
        self.assertEqual(provider_state["last_status"], 304)
        self.assertTrue(provider_state["has_cached_validators"])
        stored_state = journal.provider_state("et_markets")
        self.assertEqual(stored_state["etag"], etag)
        self.assertEqual(stored_state["last_modified"], last_modified)

        # Repeated failures back off exponentially (provider min interval 300s).
        clock.advance(seconds=301)
        fetcher.payloads["et_markets"] = ProviderFetchError(
            "http_error", "HTTP 500 from provider.", status_code=500, retry_after_seconds=None
        )
        first_backoff = service.refresh()["run"]["providers"][0]
        self.assertEqual(first_backoff["status"], "error")
        self.assertEqual(first_backoff["retry_after_seconds"], 300)
        self.assertEqual(first_backoff["next_allowed_at"], "2026-12-28T16:17:02+00:00")
        clock.advance(seconds=301)
        second_backoff = service.refresh()["run"]["providers"][0]
        self.assertEqual(second_backoff["retry_after_seconds"], 600)
        self.assertEqual(second_backoff["next_allowed_at"], "2026-12-28T16:27:03+00:00")
        self.assertEqual(journal.provider_state("et_markets")["consecutive_failures"], 2)

        # Retry-After is bounded to 24 hours and unexpected exceptions are sanitized.
        clock.advance(seconds=601)
        fetcher.payloads["et_markets"] = ProviderFetchError(
            "rate_limited", "Too many requests.", status_code=429, retry_after_seconds=999_999
        )
        bounded = service.refresh()["run"]["providers"][0]
        self.assertEqual(bounded["retry_after_seconds"], 86_400)
        clock.advance(seconds=86_401)
        fetcher.payloads["et_markets"] = RuntimeError("secret internal details")
        with self.assertLogs("backend.news.service", level="ERROR"):
            unexpected = service.refresh()["run"]["providers"][0]
        self.assertEqual(unexpected["status"], "error")
        self.assertEqual(unexpected["error_code"], "unexpected_fetch_error")
        self.assertEqual(unexpected["error"], "Unexpected provider fetch error.")
        self.assertNotIn("secret", str(unexpected))

    def test_dedupe_exact_near_duplicates_are_stored_and_excluded(self):
        start = BASE_NOW
        et_items = [
            make_item(
                external_id="et-a",
                url="https://et.example/a",
                title="Reliance Industries shares jump 5% after strong Q3 results",
                summary="Net profit rises 12%.",
                published_at=start - timedelta(minutes=20),
            ),
            make_item(
                external_id="et-b",
                url="https://et.example/b",
                title="TCS wins large order from global bank",
                summary="Order worth Rs 1,200 crore.",
                published_at=start - timedelta(minutes=15),
            ),
        ]
        mint_items = [
            make_item(
                provider_id="mint_markets",
                source_name="Mint",
                source_url="https://mint.example/rss",
                external_id="mint-c",
                url="https://mint.example/c",
                title="Reliance Industries shares jump 5% after strong Q3 results",
                summary="Net profit rises 12%.",
                published_at=start - timedelta(minutes=18),
            ),
            make_item(
                provider_id="mint_markets",
                source_name="Mint",
                source_url="https://mint.example/rss",
                external_id="mint-d",
                url="https://mint.example/d",
                title="Strong Q3 results: Reliance Industries shares jump 5%",
                summary="Net profit rises 12%.",
                published_at=start - timedelta(minutes=16),
            ),
            make_item(
                provider_id="mint_markets",
                source_name="Mint",
                source_url="https://mint.example/rss",
                external_id="mint-e",
                url="https://mint.example/e",
                title="Infosys shares fall after weak guidance",
                summary="Brokerage cuts target price.",
                published_at=start - timedelta(minutes=10),
            ),
        ]
        fetcher = FakeFetcher({
            "et_markets": fetch_result(et_items),
            "mint_markets": fetch_result(mint_items),
        })
        service, journal, _clock = self.make_service(
            providers=("et_markets", "mint_markets"), fetcher=fetcher
        )
        run = service.refresh()["run"]
        self.assertEqual(run["status"], "ok")
        self.assertEqual(run["inserted_count"], 5)
        self.assertEqual(run["duplicate_count"], 2)

        feed = service.feed()
        self.assertEqual(feed["total"], 3)
        all_feed = service.feed(include_duplicates=True)
        self.assertEqual(all_feed["total"], 5)
        duplicates = [event for event in all_feed["events"] if event["is_duplicate"]]
        self.assertEqual(len(duplicates), 2)
        et_event = next(
            event for event in feed["events"]
            if event["provider_id"] == "et_markets" and event["primary_symbol"] == "RELIANCE"
        )
        by_reason = {
            event["duplicate_reason"]: event
            for event in all_feed["events"]
            if event["duplicate_of"] == et_event["event_id"]
        }
        self.assertEqual(set(by_reason), {"same_title_key", "near_duplicate_title"})
        detail = service.event_detail(et_event["event_id"])
        self.assertEqual(detail["duplicate_count"], 2)
        self.assertEqual(detail["correction_count"], 0)
        self.assertEqual(
            {item["duplicate_reason"] for item in detail["duplicates"]},
            {"same_title_key", "near_duplicate_title"},
        )
        self.assertEqual(
            {item["event_id"] for item in detail["duplicates"]},
            {event["event_id"] for event in duplicates},
        )

        # Duplicates stay queryable explicitly and never become unique matches.
        self.assertEqual(service.feed(symbol="RELIANCE")["total"], 1)
        self.assertEqual(service.feed(symbol="RELIANCE", include_duplicates=True)["total"], 3)
        summary = service.summary()
        self.assertEqual(summary["event_count"], 3)
        self.assertEqual(
            {item["symbol"] for item in summary["symbols"]},
            {"INFY", "RELIANCE", "TCS"},
        )
        self.assertEqual(journal.counts(now_iso="2026-12-28T16:00:00+00:00")["duplicate_events"], 2)

    def test_unchanged_refetch_and_correction_revision(self):
        start = BASE_NOW
        original = make_item(
            external_id="et-1",
            url="https://example.com/et-1",
            title="Reliance Industries shares jump 5% after strong Q3 results",
            summary="Net profit rises 12% to Rs 5,000 crore; beats estimates.",
            published_at=start - timedelta(hours=1),
        )
        fetcher = FakeFetcher({"et_markets": fetch_result([original])})
        service, journal, clock = self.make_service(fetcher=fetcher, cooldown=0)
        first = service.refresh()["run"]
        self.assertEqual(first["inserted_count"], 1)
        event_id = service.feed()["events"][0]["event_id"]

        clock.advance(minutes=5)
        unchanged = service.refresh()["run"]
        self.assertEqual(unchanged["unchanged_count"], 1)
        self.assertEqual(unchanged["inserted_count"], 0)
        self.assertEqual(unchanged["updated_count"], 0)
        detail = service.event_detail(event_id)
        self.assertEqual(detail["event"]["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(detail["event"]["last_observed_at"], "2026-12-28T16:05:00+00:00")
        self.assertEqual(detail["corrections"], [])
        self.assertEqual(detail["event"]["sentiment"], "positive")

        clock.advance(minutes=5)
        fetcher.payloads["et_markets"] = fetch_result([
            make_item(
                external_id="et-1",
                url="https://example.com/et-1?utm_medium=social",
                title="Reliance Industries shares fall after weak Q3 results",
                summary="Net loss widens; company misses estimates.",
                published_at=start - timedelta(hours=1),
            )
        ])
        revised = service.refresh()["run"]
        self.assertEqual(revised["updated_count"], 1)
        self.assertEqual(revised["inserted_count"], 0)
        detail = service.event_detail(event_id)
        self.assertEqual(detail["correction_count"], 1)
        self.assertEqual(detail["event"]["title"], "Reliance Industries shares fall after weak Q3 results")
        self.assertEqual(detail["event"]["sentiment"], "negative")
        self.assertLess(detail["event"]["scores"]["event"]["signed_score"], 0)
        self.assertEqual(detail["event"]["first_observed_at"], "2026-12-28T16:00:00+00:00")
        correction = detail["corrections"][0]
        self.assertEqual(correction["observed_at"], "2026-12-28T16:10:00+00:00")
        self.assertEqual(
            correction["changes"]["before"]["title"],
            "Reliance Industries shares jump 5% after strong Q3 results",
        )
        self.assertEqual(
            correction["changes"]["after"]["title"],
            "Reliance Industries shares fall after weak Q3 results",
        )
        self.assertIn("sentiment", correction["changes"]["changed_fields"])
        self.assertEqual(journal.counts()["events"], 1)
        self.assertEqual(len(journal.list_ingest_runs(limit=10)), 3)

    def test_future_published_at_is_clamped_and_missing_time_inferred(self):
        start = BASE_NOW
        fetcher = FakeFetcher({
            "et_markets": fetch_result([
                make_item(
                    external_id="future",
                    url="https://example.com/future",
                    title="Reliance Industries shares jump after strong results",
                    published_at=start + timedelta(hours=2),
                ),
                make_item(
                    external_id="missing",
                    url="https://example.com/missing",
                    title="TCS wins large order from global bank",
                    published_at=None,
                ),
            ])
        })
        service, _journal, clock = self.make_service(fetcher=fetcher, cooldown=0)
        run = service.refresh()["run"]
        self.assertEqual(run["inserted_count"], 2)
        events = {event["source_meta"].get("feed_title", "") or event["title"]: event for event in service.feed()["events"]}
        future = next(event for event in events.values() if event["title"].startswith("Reliance"))
        missing = next(event for event in events.values() if event["title"].startswith("TCS"))
        self.assertTrue(future["published_at_clamped"])
        self.assertFalse(future["published_at_inferred"])
        self.assertEqual(future["published_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(future["effective_time"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(future["scores"]["recency_decay"], 1.0)
        self.assertTrue(missing["published_at_inferred"])
        self.assertFalse(missing["published_at_clamped"])
        self.assertEqual(missing["published_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(missing["effective_time"], "2026-12-28T16:00:00+00:00")

        # An existing inferred timestamp is not moved forward on later observation.
        clock.advance(minutes=10)
        fetcher.payloads["et_markets"] = fetch_result([
            make_item(
                external_id="missing",
                url="https://example.com/missing",
                title="TCS wins large order from global bank",
                published_at=None,
            )
        ])
        service.refresh()
        detail = service.event_detail(missing["event_id"])
        self.assertTrue(detail["event"]["published_at_inferred"])
        self.assertEqual(detail["event"]["published_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(detail["event"]["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(detail["event"]["last_observed_at"], "2026-12-28T16:10:00+00:00")

    def test_no_providers_lock_conflict_and_invalid_ai_config(self):
        service, journal, clock = self.make_service(providers=(), cooldown=60)
        self.assertTrue(service._refresh_lock.acquire(blocking=False))
        try:
            self.assertTrue(service.status()["cooldown"]["in_progress"])
            with self.assertRaises(NewsConflictError):
                service.refresh()
        finally:
            service._refresh_lock.release()

        no_providers = service.refresh()
        self.assertEqual(no_providers["run"]["status"], "no_providers")
        self.assertEqual(no_providers["run"]["providers"], [])
        self.assertFalse(no_providers["status"]["cooldown"]["in_progress"])
        self.assertEqual(no_providers["status"]["enabled_provider_ids"], [])
        self.assertEqual(journal.list_ingest_runs(limit=5)[0]["status"], "no_providers")

        # A no-provider run did not touch the network and does not trigger cooldown.
        clock.advance(seconds=1)
        self.assertEqual(service.refresh()["run"]["status"], "no_providers")

        invalid = self.make_service(
            ai_enabled=True,
            ai_url="http://example.com/api/generate",
            ai_model="remote-model",
        )[0]
        ai_status = invalid.status()["ai"]
        self.assertFalse(ai_status["enabled"])
        self.assertTrue(ai_status["requested_enabled"])
        self.assertEqual(ai_status["provider"], "invalid_config")
        self.assertIn("loopback", ai_status["config_error"].lower())
        self.assertIn("deterministic heuristics remain authoritative", ai_status["note"])
        self.assertIsInstance(invalid.analyzer, NullAnalyzer)

        missing_model = self.make_service(
            ai_enabled=True,
            ai_url="http://127.0.0.1:11434/api/generate",
            ai_model="   ",
        )[0]
        self.assertEqual(missing_model.status()["ai"]["provider"], "invalid_config")
        self.assertIn("model", missing_model.status()["ai"]["config_error"].lower())

    def test_ai_assessment_is_budgeted_supplementary_and_skips_duplicates(self):
        analyzer = FakeAnalyzer()
        start = BASE_NOW
        fetcher = FakeFetcher({
            "et_markets": fetch_result([
                make_item(
                    external_id="a",
                    url="https://example.com/a",
                    title="Reliance Industries shares jump 5% after strong Q3 results",
                    summary="Net profit rises.",
                    published_at=start - timedelta(minutes=20),
                ),
                make_item(
                    external_id="b",
                    url="https://example.com/b",
                    title="TCS wins large order from global bank",
                    summary="Order worth Rs 1,200 crore.",
                    published_at=start - timedelta(minutes=15),
                ),
                make_item(
                    external_id="c",
                    url="https://example.com/c",
                    title="Reliance Industries shares jump 5% after strong Q3 results",
                    summary="Net profit rises.",
                    published_at=start - timedelta(minutes=10),
                ),
            ])
        })
        service, _journal, _clock = self.make_service(
            fetcher=fetcher, analyzer=analyzer, cooldown=0, ai_max=1
        )
        run = service.refresh()["run"]
        self.assertEqual(run["summary"]["ai_budget_remaining"], 0)
        self.assertEqual(len(analyzer.calls), 1)
        self.assertEqual(
            set(analyzer.calls[0]["article"]),
            {"title", "summary", "source_name", "published_at"},
        )
        self.assertNotIn("summary_for_ai", analyzer.calls[0]["article"])
        self.assertEqual(analyzer.calls[0]["deterministic"]["category"], "earnings")
        self.assertFalse(analyzer.calls[0]["deterministic"]["calibrated_probability"])

        all_events = service.feed(include_duplicates=True)["events"]
        by_external = {event["external_id"]: event for event in all_events}
        first = by_external["a"]
        self.assertTrue(first["ai"]["enabled"])
        self.assertTrue(first["ai"]["attempted"])
        self.assertTrue(first["ai"]["accepted"])
        self.assertFalse(first["ai"]["applied_to_scores"])
        self.assertEqual(first["ai"]["assessment"]["category"], "general")
        # Deterministic fields are not overwritten by the supplemental AI output.
        self.assertEqual(first["category"], "earnings")
        self.assertEqual(first["primary_symbol"], "RELIANCE")
        self.assertGreater(first["scores"]["event"]["signed_score"], 0)
        self.assertEqual(first["scores"]["event"]["signed_score"], round(
            100 * first["sentiment_score"] * first["materiality"] * first["relevance"] * first["scores"]["recency_decay"], 2
        ))

        second = by_external["b"]
        self.assertTrue(second["ai"]["enabled"])
        self.assertFalse(second["ai"]["attempted"])
        self.assertIn("budget", second["ai"]["note"].lower())
        third = by_external["c"]
        self.assertTrue(third["is_duplicate"])
        self.assertTrue(third["ai"]["enabled"])
        self.assertFalse(third["ai"]["attempted"])
        self.assertIn("duplicate", third["ai"]["note"].lower())

        status_ai = service.status()["ai"]
        self.assertTrue(status_ai["enabled"])
        self.assertEqual(status_ai["provider"], "fake_local_analyzer")
        self.assertFalse(status_ai["applied_to_scores"])
        self.assertFalse(status_ai["live_verified"])


class ImportTests(NewsServiceTestCase):
    def base_payload(self, **overrides):
        payload = {
            "authorized": True,
            "source_label": "Operator research notes",
            "authorization_note": "Public company press release manually compiled by operator.",
            "records": [
                {
                    "title": "Reliance Industries shares jump 5% after strong Q3 results",
                    "summary": "<p>Net profit rises 12%.</p><script>alert(1)</script>",
                    "url": "https://example.com/release?utm_source=manual",
                    "published_at": "2026-12-28T20:30:00+05:30",
                    "external_id": "manual-1",
                }
            ],
        }
        payload.update(overrides)
        return payload

    def test_import_requires_explicit_authorization_and_valid_shape(self):
        service, journal, _clock = self.make_service(providers=())
        cases = [
            ({"records": []}, NewsAuthorizationError),
            ({"authorized": False, "records": []}, NewsAuthorizationError),
            ({"authorized": 1, "records": []}, NewsAuthorizationError),
            ({"authorized": "true", "records": []}, NewsAuthorizationError),
        ]
        for payload, error in cases:
            with self.subTest(payload=payload):
                with self.assertRaises(error):
                    service.import_records(payload)

        invalid_payloads = [
            "not-a-mapping",
            {"authorized": True, "records": []},
            {"authorized": True, "authorization_note": "note", "records": []},
            {"authorized": True, "source_label": "label", "records": []},
            {"authorized": True, "source_label": "label", "authorization_note": "note"},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "records": [],
             "csv": "title\nx"},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "records": "nope"},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "csv": 42},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "content": 42},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "content": "not json",
             "format": "json"},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "content": "x", "format": "xml"},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "records": []},
            {"authorized": True, "source_label": "label", "authorization_note": "note", "csv": ""},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=str(payload)[:80]):
                with self.assertRaises(ValueError):
                    service.import_records(payload)

        too_many = [{"title": f"Headline {index}"} for index in range(MAX_IMPORT_RECORDS + 1)]
        with self.assertRaises(ValueError):
            service.import_records(self.base_payload(records=too_many))
        malformed_csv = self.base_payload()
        malformed_csv.pop("records")
        malformed_csv["csv"] = "title,extra\nA,B\nC,D,E\n"
        with self.assertRaises(ValueError):
            service.import_records(malformed_csv)

        self.assertEqual(journal.counts()["events"], 0)
        self.assertEqual(journal.list_imports(), [])
        self.assertEqual(journal.list_ingest_runs(), [])

    def test_import_records_sanitizes_classifies_and_audits_without_ingest_run(self):
        service, journal, clock = self.make_service(providers=())
        payload = self.base_payload()
        payload["records"].append({
            "title": "TCS wins large order from global bank",
            "summary": "Order worth Rs 1,200 crore.",
            "url": "https://example.com/tcs-order",
            "published_at": "Mon, 28 Dec 2026 10:00:00 +0530",
            "source_name": "Company filing",
        })
        payload["records"].extend([
            {"summary": "Missing title", "url": "https://example.com/no-title"},
            {"title": "Bad URL", "url": "javascript:alert(1)"},
            {"title": "Bad date", "published_at": "not-a-date"},
            "not-an-object",
        ])
        response = service.import_records(payload)
        audit = response["import"]
        self.assertTrue(audit["import_id"].startswith("ni_"))
        self.assertEqual(audit["imported_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(audit["source_label"], "Operator research notes")
        self.assertEqual(
            audit["authorization_note"],
            "Public company press release manually compiled by operator.",
        )
        self.assertEqual(audit["format"], "json")
        self.assertEqual(audit["submitted_count"], 6)
        self.assertEqual(audit["accepted_count"], 2)
        self.assertEqual(audit["duplicate_count"], 0)
        self.assertEqual(audit["rejected_count"], 4)
        self.assertEqual(
            [item["reason"] for item in audit["summary"]["rejected_details"]],
            ["missing_title", "invalid_url", "invalid_published_at", "record_not_object"],
        )
        self.assertTrue(audit["summary"]["authorization_acknowledged"])
        self.assertEqual(audit["summary"]["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertIn("import time as first_observed_at", audit["summary"]["note"])
        self.assertEqual(len(audit["content_sha256"]), 64)
        self.assertFalse(response["calibrated_probability"])
        self.assertEqual(response["score_method"], "deterministic_heuristic_v1")
        self.assertTrue(response["disclosures"])
        self.assertEqual(response["counts"]["events"], 2)

        feed = service.feed()
        self.assertEqual(feed["total"], 2)
        events = {event["title"]: event for event in feed["events"]}
        reliance = events["Reliance Industries shares jump 5% after strong Q3 results"]
        self.assertEqual(reliance["provider_id"], IMPORT_PROVIDER_ID)
        self.assertEqual(reliance["fetched_via"], "import")
        self.assertEqual(reliance["source_name"], "Operator research notes")
        self.assertEqual(reliance["summary"], "Net profit rises 12%.")
        self.assertNotIn("<", reliance["summary"])
        self.assertEqual(reliance["url"], "https://example.com/release")
        self.assertEqual(reliance["published_at"], "2026-12-28T15:00:00+00:00")
        self.assertEqual(reliance["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(reliance["effective_time"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(reliance["source_meta"]["import_source_label"], "Operator research notes")
        self.assertEqual(reliance["source_meta"]["attribution"], "Operator research notes")
        self.assertFalse(reliance["is_duplicate"])
        self.assertEqual(reliance["primary_symbol"], "RELIANCE")

        tcs = events["TCS wins large order from global bank"]
        self.assertEqual(tcs["source_name"], "Company filing")
        self.assertEqual(tcs["source_meta"]["import_source_label"], "Operator research notes")
        self.assertEqual(tcs["primary_symbol"], "TCS")
        self.assertEqual(tcs["published_at"], "2026-12-28T04:30:00+00:00")
        self.assertEqual(tcs["external_id"], "example.com/tcs-order")

        # Imports are audited but never create network ingest runs.
        self.assertEqual(journal.list_ingest_runs(), [])
        status = service.status()
        self.assertEqual(status["last_import"]["import_id"], audit["import_id"])
        self.assertEqual(len(status["recent_imports"]), 1)
        self.assertEqual(status["recent_runs"], [])
        self.assertEqual(service.feed(provider_id=IMPORT_PROVIDER_ID)["total"], 2)
        self.assertEqual(service.feed(provider_id="et_markets")["total"], 0)

        # A repeated import is idempotent and preserves the original observation time.
        clock.advance(minutes=15)
        repeat = service.import_records(self.base_payload(records=payload["records"][:1]))
        self.assertEqual(repeat["import"]["accepted_count"], 1)
        self.assertEqual(repeat["import"]["summary"]["unchanged"], 1)
        detail = service.event_detail(reliance["event_id"])
        self.assertEqual(detail["event"]["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(detail["event"]["last_observed_at"], "2026-12-28T16:15:00+00:00")
        self.assertEqual(len(service.status()["recent_imports"]), 2)

    def test_import_csv_and_content_formats_and_duplicate_detection(self):
        service, _journal, clock = self.make_service(providers=())
        csv_text = (
            "\ufefftitle,url,published_at,summary\n"
            "Reliance Industries shares jump 5% after strong Q3 results,https://example.com/r1,"
            "2026-12-28T20:00:00+05:30,Net profit rises 12%.\n"
            "Strong Q3 results: Reliance Industries shares jump 5%,https://example.com/r2,"
            "2026-12-28T20:05:00+05:30,Reordered duplicate headline.\n"
            "\n"
            "TCS wins large order from global bank,https://example.com/tcs,"
            "bad-date,Order worth Rs 1200 crore.\n"
        )
        csv_result = service.import_records({
            "authorized": True,
            "source_label": "CSV export",
            "authorization_note": "Operator exported public headlines.",
            "csv": csv_text,
        })
        audit = csv_result["import"]
        self.assertEqual(audit["format"], "csv")
        self.assertEqual(audit["submitted_count"], 3)
        self.assertEqual(audit["accepted_count"], 2)
        self.assertEqual(audit["duplicate_count"], 1)
        self.assertEqual(audit["rejected_count"], 1)
        self.assertEqual(audit["summary"]["rejected_details"][0]["row"], 2)
        self.assertEqual(audit["summary"]["rejected_details"][0]["reason"], "invalid_published_at")
        feed = service.feed()
        self.assertEqual(feed["total"], 1)
        self.assertEqual(service.feed(include_duplicates=True)["total"], 2)
        all_events = service.feed(include_duplicates=True)["events"]
        duplicate = next(event for event in all_events if event["is_duplicate"])
        self.assertEqual(duplicate["duplicate_reason"], "near_duplicate_title")
        self.assertEqual(duplicate["provider_id"], IMPORT_PROVIDER_ID)

        # JSON content auto-detection accepts a wrapped records object.
        clock.advance(minutes=5)
        json_content = '{"records": [{"title": "Infosys shares fall after weak guidance", "url": "https://example.com/infy"}]}'
        json_result = service.import_records({
            "authorized": True,
            "source_label": "JSON export",
            "authorization_note": "Operator exported public headlines.",
            "content": json_content,
        })
        self.assertEqual(json_result["import"]["format"], "json")
        self.assertEqual(json_result["import"]["accepted_count"], 1)
        self.assertEqual(json_result["import"]["summary"]["inserted"], 1)
        self.assertEqual(json_result["import"]["imported_at"], "2026-12-28T16:05:00+00:00")
        infy = next(
            event for event in service.feed(symbol="INFY")["events"]
            if event["title"] == "Infosys shares fall after weak guidance"
        )
        # Missing published_at in an import is inferred from the import time.
        self.assertTrue(infy["published_at_inferred"])
        self.assertEqual(infy["published_at"], "2026-12-28T16:05:00+00:00")
        self.assertEqual(infy["first_observed_at"], "2026-12-28T16:05:00+00:00")

        # Explicit CSV content with format hint.
        clock.advance(minutes=5)
        csv_result_2 = service.import_records({
            "authorized": True,
            "source_label": "CSV content export",
            "authorization_note": "Operator exported public headlines.",
            "content": "title,url\nWipro shares fall after weak guidance,https://example.com/wipro\n",
            "format": "csv",
        })
        self.assertEqual(csv_result_2["import"]["format"], "csv")
        self.assertEqual(csv_result_2["import"]["accepted_count"], 1)
        self.assertEqual(service.feed()["total"], 3)
        self.assertEqual(service.feed(include_duplicates=True)["total"], 4)
        self.assertEqual(len(service.status()["recent_imports"]), 3)


class QueryTests(NewsServiceTestCase):
    def seed_events(self):
        fetcher = FakeFetcher({})
        service, journal, clock = self.make_service(fetcher=fetcher, cooldown=60)
        clock.now = BASE_NOW - timedelta(hours=4)
        fetcher.payloads["et_markets"] = fetch_result([
            make_item(
                external_id="tcs",
                url="https://example.com/tcs",
                title="TCS wins large order from global bank",
                summary="Order worth Rs 1,200 crore.",
                published_at=clock.now - timedelta(minutes=10),
            ),
        ])
        service.refresh()
        clock.now = BASE_NOW - timedelta(hours=1)
        fetcher.payloads["et_markets"] = fetch_result([
            make_item(
                external_id="pos",
                url="https://example.com/pos",
                title="Reliance Industries shares jump 5% after strong Q3 results",
                summary="Net profit rises 12%.",
                published_at=clock.now - timedelta(minutes=30),
            ),
        ])
        service.refresh()
        clock.now = BASE_NOW
        fetcher.payloads["et_markets"] = fetch_result([
            make_item(
                external_id="neg",
                url="https://example.com/neg",
                title="SEBI imposes penalty on Reliance Industries for disclosure lapses",
                summary="Regulator orders fine of Rs 2 crore.",
                published_at=clock.now - timedelta(minutes=30),
            ),
        ])
        service.refresh()
        return service, journal, clock

    def test_feed_filters_detail_lookup_and_argument_validation(self):
        service, _journal, _clock = self.seed_events()
        self.assertEqual(service.feed(symbol="RELIANCE-EQ")["total"], 2)
        self.assertEqual(service.feed(symbol="reliance.ns")["total"], 2)
        self.assertEqual(service.feed(symbol="TCS")["total"], 1)
        self.assertEqual(service.feed(symbol="UNKNOWN")["total"], 0)
        self.assertEqual(service.feed(symbol="  ")["total"], 3)
        self.assertEqual(service.feed(category="earnings")["total"], 1)
        self.assertEqual(service.feed(category="ORDERS_CONTRACTS")["total"], 1)
        self.assertEqual(service.feed(sentiment="positive")["total"], 2)
        self.assertEqual(service.feed(sentiment="negative")["total"], 1)
        self.assertEqual(service.feed(scope="company")["total"], 3)
        self.assertEqual(service.feed(scope="market")["total"], 0)
        self.assertEqual(service.feed(provider_id="et_markets")["total"], 3)
        self.assertEqual(service.feed(provider_id="mint_markets")["total"], 0)
        self.assertEqual(
            service.feed(since="2026-12-28T14:00:00+00:00")["total"], 2
        )
        self.assertEqual(
            service.feed(until="2026-12-28T13:30:00+00:00")["total"], 1
        )
        page = service.feed(limit=1, offset=1)
        self.assertEqual(page["total"], 3)
        self.assertEqual(page["count"], 1)
        self.assertEqual(page["limit"], 1)
        self.assertEqual(page["offset"], 1)
        self.assertEqual(service.feed(limit=9999)["limit"], 500)
        self.assertEqual(service.feed(limit=-5)["limit"], 1)
        self.assertEqual(service.feed(offset=-3)["offset"], 0)

        invalid_arguments = [
            {"category": "unknown"},
            {"sentiment": "bullish"},
            {"scope": "global"},
            {"since": "2026-12-28T14:00:00"},
            {"until": "not-a-date"},
            {"since": "2026-12-28T15:00:00+00:00", "until": "2026-12-28T14:00:00+00:00"},
        ]
        for kwargs in invalid_arguments:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    service.feed(**kwargs)

        detail = service.event_detail(service.feed(symbol="TCS")["events"][0]["event_id"])
        self.assertIn("event", detail)
        self.assertIn("duplicates", detail)
        self.assertIn("corrections", detail)
        self.assertEqual(detail["duplicate_count"], 0)
        self.assertEqual(detail["correction_count"], 0)
        self.assertFalse(detail["calibrated_probability"])
        self.assertTrue(detail["disclosures"])
        with self.assertRaises(NewsNotFound):
            service.event_detail("nw_missing")
        with self.assertRaises(ValueError):
            service.event_detail("   ")

    def test_summary_symbol_conflicts_focus_and_limits(self):
        service, _journal, _clock = self.seed_events()
        summary = service.summary()
        self.assertEqual(summary["event_count"], 3)
        self.assertEqual(summary["total_symbols"], 2)
        self.assertTrue(summary["read_only"])
        self.assertTrue(summary["look_ahead_safe"])
        self.assertFalse(summary["triggers_provider_requests"])
        self.assertTrue(summary["is_current_snapshot"])
        self.assertFalse(summary["calibrated_probability"])
        self.assertEqual(summary["window_hours"], 72.0)
        self.assertEqual(summary["half_life_hours"], 24.0)
        self.assertIn("RELIANCE", summary["known_symbols"])
        self.assertIn("TCS", summary["known_symbols"])
        symbols = {item["symbol"]: item for item in summary["symbols"]}
        self.assertEqual(set(symbols), {"RELIANCE", "TCS"})
        reliance = symbols["RELIANCE"]
        self.assertEqual(reliance["event_count"], 2)
        self.assertTrue(reliance["conflict_detected"])
        self.assertEqual(reliance["conflict_penalty_factor"], 0.5)
        self.assertEqual(reliance["positive_event_count"], 1)
        self.assertEqual(reliance["negative_event_count"], 1)
        self.assertEqual(len(reliance["conflicting_event_ids"]), 2)
        self.assertEqual(reliance["net_signed_score"], round(reliance["raw_signed_score_sum"] * 0.5, 2))
        self.assertFalse(reliance["calibrated_probability"])
        self.assertLessEqual(reliance["contributions_total"], 25)
        self.assertFalse(reliance["contributions_truncated"])
        self.assertEqual([item["symbol"] for item in summary["conflicts"]], ["RELIANCE"])
        self.assertEqual(summary["conflicts"][0]["positive_event_count"], 1)
        self.assertEqual(summary["conflicts"][0]["negative_event_count"], 1)
        self.assertEqual(summary["market"]["event_count"], 3)
        self.assertTrue(summary["market"]["primary_only"])
        self.assertTrue(summary["market"]["conflict_detected"])
        self.assertEqual(summary["focus"], None)

        focused = service.summary(symbol="reliance-eq", window_hours=72, limit=1)
        self.assertEqual(focused["focus"]["symbol"], "RELIANCE")
        self.assertTrue(focused["focus"]["known_symbol"])
        self.assertTrue(focused["focus"]["conflict_detected"])
        self.assertEqual(len(focused["symbols"]), 1)
        self.assertEqual(focused["total_symbols"], 2)
        unknown_focus = service.summary(symbol="NOTREAL")
        self.assertEqual(unknown_focus["focus"]["event_count"], 0)
        self.assertFalse(unknown_focus["focus"]["known_symbol"])
        short_window = service.summary(window_hours=1.5)
        self.assertEqual(short_window["event_count"], 2)
        self.assertEqual([item["symbol"] for item in short_window["symbols"]], ["RELIANCE"])
        self.assertNotIn("TCS", {item["symbol"] for item in short_window["symbols"]})
        self.assertTrue(short_window["market"]["conflict_detected"])

        for kwargs in (
            {"window_hours": 0},
            {"window_hours": 721},
            {"symbol": "bad symbol!"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    service.summary(**kwargs)
        self.assertEqual(len(service.summary(limit=1000)["symbols"]), 2)
        self.assertEqual(len(service.summary(limit=1)["symbols"]), 1)
        self.assertEqual(service.summary(limit=1)["total_symbols"], 2)
        self.assertEqual(len(service.summary(limit=0)["symbols"]), 1)


if __name__ == "__main__":
    unittest.main()
