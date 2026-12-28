"""HTTP API tests for Breaking News Intelligence routes (offline, isolated)."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.news.providers import ProviderFetchError
from report_api import app
from tests.news_helpers import BASE_NOW, FakeFetcher, MutableClock, fetch_result, make_item

DASH = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}
JSON_HEADERS = dict(DASH, **{"Content-Type": "application/json"})

GET_ROUTES = (
    "/api/news/status",
    "/api/news/feed",
    "/api/news/summary",
    "/api/news/research/events?as_of=2026-12-28T16:00:00%2B00:00",
    "/api/news/research/symbols/RELIANCE?as_of=2026-12-28T16:00:00%2B00:00",
)


class NewsApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.news_root = self.root / "news"

    @contextmanager
    def client(self, *, providers="none", cooldown=60, fetcher=None, clock=None):
        broker = Mock()
        broker.close.return_value = None
        paper = Mock()
        paper.controller = None
        env = {
            "NIGHT_TRADER_SESSION_CONFIG": "",
            "NIGHT_TRADER_SESSION_FEED": "",
            "NIGHT_TRADER_SESSION_OUTPUT": "",
            "NIGHT_TRADER_NEWS_ROOT": str(self.news_root),
            "NIGHT_TRADER_NEWS_PROVIDERS": providers,
            "NIGHT_TRADER_NEWS_REFRESH_COOLDOWN_SECONDS": str(cooldown),
            "NIGHT_TRADER_NEWS_AI_ENABLED": "0",
        }
        with patch("report_api.DashboardPaper", return_value=paper), \
                patch("report_api.DashboardKotak", return_value=broker), \
                patch("report_api.ResearchJournal", return_value=Mock()), \
                patch.dict(os.environ, env):
            with TestClient(
                app, base_url="http://localhost", client=("127.0.0.1", 40000)
            ) as client:
                service = app.state.news_service
                if fetcher is not None:
                    service.fetcher = fetcher
                if clock is not None:
                    service._now = clock
                yield client, service

    def import_fixture(self, client, records, *, label="API fixture"):
        response = client.post(
            "/api/news/import",
            json={
                "authorized": True,
                "source_label": label,
                "authorization_note": "Operator-authorized test import.",
                "records": records,
            },
            headers=JSON_HEADERS,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response

    def seed_via_import(self, client):
        return self.import_fixture(client, [
            {
                "title": "Reliance Industries shares jump 5% after strong Q3 results",
                "summary": "Net profit rises 12%.",
                "url": "https://example.com/r1",
                "published_at": "2026-12-28T14:00:00+00:00",
                "external_id": "r1",
            },
            {
                "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
                "summary": "Regulator orders fine of Rs 2 crore.",
                "url": "https://example.com/r2",
                "published_at": "2026-12-28T15:00:00+00:00",
                "external_id": "r2",
            },
            {
                "title": "TCS wins large order from global bank",
                "summary": "Order worth Rs 1,200 crore.",
                "url": "https://example.com/t1",
                "published_at": "2026-12-28T15:15:00+00:00",
                "external_id": "t1",
            },
        ])

    # ------------------------------------------------------------ auth
    def test_all_routes_require_dashboard_loopback_origin_and_header(self):
        with self.client() as (client, _service):
            self.assertEqual(client.get("/api/news/status").status_code, 403)
            self.assertEqual(client.get("/api/news/status", headers={"X-Night-Trader-Dashboard": "0"}).status_code, 403)
            self.assertEqual(
                client.get("/api/news/status", headers=dict(DASH, Origin="http://evil.example")).status_code,
                403,
            )
            for route in GET_ROUTES:
                with self.subTest(route=route):
                    self.assertEqual(client.get(route).status_code, 403)
                    self.assertEqual(
                        client.get(route, headers={"X-Night-Trader-Dashboard": "0"}).status_code,
                        403,
                    )
                    self.assertEqual(
                        client.get(route, headers=dict(DASH, Origin="http://evil.example")).status_code,
                        403,
                    )
                    allowed = client.get(route, headers=DASH)
                    self.assertEqual(allowed.status_code, 200, route)
                    self.assertEqual(allowed.headers.get("cache-control"), "no-store")

            for route in ("/api/news/refresh", "/api/news/import"):
                with self.subTest(route=route):
                    self.assertEqual(client.post(route, json={}).status_code, 403)
                    self.assertEqual(
                        client.post(route, json={}, headers={"X-Night-Trader-Dashboard": "1"}).status_code,
                        403,
                    )
                    self.assertEqual(
                        client.post(route, json={}, headers=dict(JSON_HEADERS, Origin="http://evil.example")).status_code,
                        403,
                    )
                    self.assertEqual(
                        client.post(route, json={}, headers=dict(DASH, **{"X-Night-Trader-Dashboard": "0"})).status_code,
                        403,
                    )

    def test_post_routes_require_json_content_type_and_origin(self):
        with self.client() as (client, _service):
            missing_origin = {"X-Night-Trader-Dashboard": "1", "Content-Type": "application/json"}
            self.assertEqual(client.post("/api/news/refresh", headers=missing_origin).status_code, 403)
            self.assertEqual(client.post("/api/news/import", json={}, headers=missing_origin).status_code, 403)
            self.assertEqual(
                client.post("/api/news/import", content=b"{}", headers=dict(DASH, **{"Content-Type": "text/plain"})).status_code,
                415,
            )
            self.assertEqual(
                client.post("/api/news/import", content=b"{not json", headers=dict(DASH, **{"Content-Type": "application/json"})).status_code,
                422,
            )
            self.assertEqual(
                client.post("/api/news/import", json=[], headers=JSON_HEADERS).status_code,
                422,
            )

    # ------------------------------------------------------------ read-only / status / feed / detail / summary
    def test_status_feed_summary_and_detail_are_read_only_and_shaped(self):
        fetcher = FakeFetcher({})
        clock = MutableClock()
        with self.client(fetcher=fetcher, clock=clock) as (client, service):
            empty_status = client.get("/api/news/status", headers=DASH)
            self.assertEqual(empty_status.status_code, 200)
            self.assertEqual(empty_status.headers.get("cache-control"), "no-store")
            payload = empty_status.json()
            self.assertTrue(payload["read_only"])
            self.assertFalse(payload["triggers_provider_requests"])
            self.assertEqual(payload["counts"]["events"], 0)
            self.assertEqual(payload["enabled_provider_ids"], [])
            self.assertTrue(payload["look_ahead_safe_research"])
            self.assertFalse(payload["calibrated_probability"])
            self.assertTrue(payload["deterministic_only_capable"])
            self.assertEqual(payload["ai"]["enabled"], False)
            self.assertEqual(len(payload["providers"]), 4)
            self.assertTrue(all(provider["enabled"] is False for provider in payload["providers"]))
            self.assertTrue(all(provider["health"] == "disabled" for provider in payload["providers"]))
            self.assertTrue(payload["disclosures"])
            self.assertEqual(fetcher.calls, [])

            # Empty reads never fabricate events.
            empty_feed = client.get("/api/news/feed", headers=DASH)
            self.assertEqual(empty_feed.status_code, 200)
            self.assertEqual(empty_feed.json()["total"], 0)
            self.assertEqual(empty_feed.json()["events"], [])
            empty_summary = client.get("/api/news/summary", headers=DASH)
            self.assertEqual(empty_summary.status_code, 200)
            self.assertEqual(empty_summary.json()["event_count"], 0)
            self.assertEqual(empty_summary.json()["symbols"], [])
            self.assertEqual(empty_summary.json()["conflicts"], [])
            self.assertEqual(client.get("/api/news/events/nw_missing", headers=DASH).status_code, 404)

            self.seed_via_import(client)
            status = client.get("/api/news/status", headers=DASH).json()
            self.assertEqual(status["counts"]["events"], 3)
            self.assertEqual(status["counts"]["matched_primary_events"], 3)
            self.assertEqual(status["counts"]["symbols_matched"], 2)
            self.assertEqual(status["last_import"]["source_label"], "API fixture")
            self.assertEqual(len(status["recent_imports"]), 1)
            self.assertEqual(status["last_run"], None)
            self.assertEqual(fetcher.calls, [])

            feed_response = client.get("/api/news/feed", headers=DASH)
            self.assertEqual(feed_response.status_code, 200)
            feed = feed_response.json()
            self.assertEqual(feed["total"], 3)
            self.assertEqual(feed["count"], 3)
            self.assertEqual(feed["limit"], 100)
            self.assertEqual(feed["offset"], 0)
            self.assertFalse(feed["calibrated_probability"])
            self.assertEqual(feed["catalog"]["categories"][0], "earnings")
            self.assertEqual(len(feed["catalog"]["sentiments"]), 4)
            events = {event["title"]: event for event in feed["events"]}
            reliance = events["Reliance Industries shares jump 5% after strong Q3 results"]
            self.assertEqual(reliance["primary_symbol"], "RELIANCE")
            self.assertEqual(reliance["category"], "earnings")
            self.assertTrue(reliance["url"].startswith("https://"))
            self.assertEqual(reliance["scores"]["method"], "deterministic_heuristic_v1")
            self.assertEqual(reliance["scores"]["event"]["visibility"], "visible")
            self.assertFalse(reliance["scores"]["calibrated_probability"])
            self.assertIn("formula", reliance["scores"])

            filtered = client.get(
                "/api/news/feed",
                params={"symbol": "RELIANCE-EQ", "sentiment": "positive", "limit": 1, "offset": 0},
                headers=DASH,
            )
            self.assertEqual(filtered.status_code, 200)
            filtered_payload = filtered.json()
            self.assertEqual(filtered_payload["total"], 1)
            self.assertEqual(filtered_payload["count"], 1)
            self.assertEqual(filtered_payload["filters"]["symbol"], "RELIANCE")
            self.assertEqual(filtered_payload["filters"]["sentiment"], "positive")
            self.assertEqual(filtered_payload["limit"], 1)
            self.assertEqual(filtered_payload["offset"], 0)
            category_filter = client.get(
                "/api/news/feed",
                params={"category": "earnings", "provider_id": "authorized_import", "scope": "company"},
                headers=DASH,
            )
            self.assertEqual(category_filter.status_code, 200)
            self.assertEqual(category_filter.json()["total"], 1)
            since_filter = client.get(
                "/api/news/feed",
                params={"since": "2026-12-28T14:30:00+00:00", "until": "2026-12-28T15:20:00+00:00"},
                headers=DASH,
            )
            self.assertEqual(since_filter.status_code, 200)
            self.assertEqual(since_filter.json()["total"], 2)
            duplicate_feed = client.get(
                "/api/news/feed", params={"include_duplicates": "true"}, headers=DASH
            )
            self.assertEqual(duplicate_feed.status_code, 200)
            self.assertEqual(duplicate_feed.json()["total"], 3)

            detail = client.get(f"/api/news/events/{reliance['event_id']}", headers=DASH)
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.headers.get("cache-control"), "no-store")
            detail_payload = detail.json()
            self.assertEqual(detail_payload["event"]["event_id"], reliance["event_id"])
            self.assertEqual(detail_payload["event"]["explanations"]["classification"]["ruleset"], "news-rules-v1")
            self.assertEqual(detail_payload["duplicate_count"], 0)
            self.assertEqual(detail_payload["correction_count"], 0)
            self.assertFalse(detail_payload["calibrated_probability"])

            summary = client.get("/api/news/summary", params={"symbol": "RELIANCE"}, headers=DASH)
            self.assertEqual(summary.status_code, 200)
            summary_payload = summary.json()
            self.assertEqual(summary_payload["event_count"], 3)
            self.assertEqual(summary_payload["total_symbols"], 2)
            self.assertEqual(summary_payload["focus"]["symbol"], "RELIANCE")
            self.assertTrue(summary_payload["focus"]["conflict_detected"])
            self.assertEqual(summary_payload["focus"]["event_count"], 2)
            self.assertEqual(len(summary_payload["symbols"]), 2)
            self.assertEqual([item["symbol"] for item in summary_payload["conflicts"]], ["RELIANCE"])
            self.assertEqual(
                {item["symbol"] for item in summary_payload["symbols"]},
                {"RELIANCE", "TCS"},
            )
            self.assertEqual(summary_payload["market"]["event_count"], 3)
            self.assertFalse(summary_payload["calibrated_probability"])
            self.assertTrue(summary_payload["is_current_snapshot"])
            limited_summary = client.get(
                "/api/news/summary", params={"window_hours": 72, "limit": 1}, headers=DASH
            )
            self.assertEqual(limited_summary.status_code, 200)
            self.assertEqual(limited_summary.json()["total_symbols"], 2)
            self.assertEqual(len(limited_summary.json()["symbols"]), 1)
            self.assertEqual(fetcher.calls, [])

    # ------------------------------------------------------------ validation and error mapping
    def test_feed_detail_summary_and_research_validation_errors(self):
        with self.client() as (client, _service):
            self.seed_via_import(client)
            bad_queries = [
                ("/api/news/feed", {"category": "unknown"}),
                ("/api/news/feed", {"sentiment": "bullish"}),
                ("/api/news/feed", {"scope": "global"}),
                ("/api/news/feed", {"since": "2026-12-28T14:00:00"}),
                ("/api/news/feed", {"since": "not-a-date"}),
                ("/api/news/feed", {"since": "2026-12-28T15:00:00+00:00", "until": "2026-12-28T14:00:00+00:00"}),
                ("/api/news/feed", {"limit": 0}),
                ("/api/news/feed", {"limit": 501}),
                ("/api/news/feed", {"offset": -1}),
                ("/api/news/summary", {"window_hours": 0.5}),
                ("/api/news/summary", {"window_hours": 721}),
                ("/api/news/summary", {"limit": 0}),
                ("/api/news/summary", {"limit": 101}),
                ("/api/news/summary", {"symbol": "bad symbol!"}),
                ("/api/news/research/events", {}),
                ("/api/news/research/events", {"as_of": "2026-12-28T16:00:00"}),
                ("/api/news/research/events", {"as_of": "not-a-date"}),
                ("/api/news/research/events", {"as_of": "2026-12-28T16:00:00+00:00", "category": "unknown"}),
                ("/api/news/research/events", {"as_of": "2026-12-28T16:00:00+00:00", "horizon_hours": 0}),
                ("/api/news/research/events", {"as_of": "2026-12-28T16:00:00+00:00", "horizon_hours": 8761}),
                ("/api/news/research/events", {"as_of": "2026-12-28T16:00:00+00:00", "limit": 0}),
                ("/api/news/research/events", {"as_of": "2026-12-28T16:00:00+00:00", "symbol": "bad symbol!"}),
                ("/api/news/research/symbols/RELIANCE", {}),
                ("/api/news/research/symbols/RELIANCE", {"as_of": "2026-12-28T16:00:00"}),
                ("/api/news/research/symbols/RELIANCE", {"as_of": "2026-12-28T16:00:00+00:00", "window_hours": 0.5}),
                ("/api/news/research/symbols/RELIANCE", {"as_of": "2026-12-28T16:00:00+00:00", "window_hours": 721}),
                ("/api/news/research/symbols/RELIANCE", {"as_of": "2026-12-28T16:00:00+00:00", "event_limit": 0}),
                ("/api/news/research/symbols/RELIANCE", {"as_of": "2026-12-28T16:00:00+00:00", "event_limit": 501}),
                ("/api/news/research/symbols/bad%20symbol", {"as_of": "2026-12-28T16:00:00+00:00"}),
            ]
            for path, params in bad_queries:
                with self.subTest(path=path, params=params):
                    response = client.get(path, params=params, headers=DASH)
                    self.assertEqual(response.status_code, 422, response.text)

    def test_storage_and_unexpected_errors_map_to_sanitized_503(self):
        with self.client() as (client, service):
            with patch.object(service.journal, "counts", side_effect=sqlite3.OperationalError("disk I/O error")):
                response = client.get("/api/news/status", headers=DASH)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"], "News storage is temporarily unavailable.")

            with patch.object(service.journal, "query_events", side_effect=OSError("disk gone")):
                response = client.get("/api/news/feed", headers=DASH)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["detail"], "News storage is temporarily unavailable.")

            with patch.object(service, "feed", side_effect=RuntimeError("secret internal path")), \
                    self.assertLogs("backend.api.routes.news", level="ERROR"):
                response = client.get("/api/news/feed", headers=DASH)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(
                response.json()["detail"],
                "The news intelligence request could not be completed.",
            )
            self.assertNotIn("secret", response.text)

    # ------------------------------------------------------------ research endpoints
    def test_research_endpoints_are_point_in_time_and_read_only(self):
        fetcher = FakeFetcher({})
        clock = MutableClock()
        with self.client(fetcher=fetcher, clock=clock) as (client, _service):
            self.seed_via_import(client)
            # All imports are observed at 16:00; a query before observation
            # must not reveal them even though publication times are earlier.
            early = client.get(
                "/api/news/research/events",
                params={"as_of": "2026-12-28T15:30:00+00:00"},
                headers=DASH,
            )
            self.assertEqual(early.status_code, 200)
            self.assertEqual(early.headers.get("cache-control"), "no-store")
            early_payload = early.json()
            self.assertEqual(early_payload["as_of"], "2026-12-28T15:30:00+00:00")
            self.assertTrue(early_payload["look_ahead_safe"])
            self.assertTrue(early_payload["read_only"])
            self.assertFalse(early_payload["triggers_provider_requests"])
            self.assertEqual(early_payload["count"], 0)
            self.assertIn("guard", early_payload)

            events_response = client.get(
                "/api/news/research/events",
                params={"as_of": "2026-12-28T16:00:00+00:00", "symbol": "RELIANCE-EQ", "horizon_hours": 24},
                headers=DASH,
            )
            self.assertEqual(events_response.status_code, 200)
            payload = events_response.json()
            self.assertEqual(payload["count"], 2)
            self.assertEqual(payload["total_matching"], 2)
            self.assertEqual(payload["filters"]["symbol"], "RELIANCE")
            self.assertEqual(payload["filters"]["horizon_hours"], 24.0)
            self.assertEqual(payload["counts_by_symbol"], {"RELIANCE": 2})
            for event in payload["events"]:
                self.assertTrue(event["look_ahead_safe"])
                self.assertTrue(event["visible_at_as_of"])
                self.assertEqual(event["as_of"], "2026-12-28T16:00:00+00:00")
                self.assertNotIn("external_id", event)

            symbol_response = client.get(
                "/api/news/research/symbols/RELIANCE",
                params={"as_of": "2026-12-28T16:00:00+00:00", "window_hours": 72},
                headers=DASH,
            )
            self.assertEqual(symbol_response.status_code, 200)
            symbol_payload = symbol_response.json()
            self.assertEqual(symbol_payload["symbol"], "RELIANCE")
            self.assertTrue(symbol_payload["known_symbol"])
            self.assertEqual(symbol_payload["event_count"], 2)
            self.assertTrue(symbol_payload["conflict_detected"])
            self.assertTrue(symbol_payload["look_ahead_safe"])
            self.assertFalse(symbol_payload["triggers_provider_requests"])
            self.assertEqual(symbol_payload["as_of"], "2026-12-28T16:00:00+00:00")
            self.assertEqual(len(symbol_payload["events"]), 2)

            unknown_symbol = client.get(
                "/api/news/research/symbols/NOTREAL",
                params={"as_of": "2026-12-28T16:00:00+00:00"},
                headers=DASH,
            )
            self.assertEqual(unknown_symbol.status_code, 200)
            self.assertFalse(unknown_symbol.json()["known_symbol"])
            self.assertEqual(unknown_symbol.json()["event_count"], 0)
            self.assertEqual(fetcher.calls, [])

    # ------------------------------------------------------------ refresh endpoint
    def test_refresh_endpoint_runs_cooldown_429_and_conflict_409(self):
        clock = MutableClock()
        fetcher = FakeFetcher({
            "et_markets": fetch_result([
                make_item(
                    external_id="et-1",
                    url="https://example.com/et-1",
                    title="Reliance Industries shares jump 5% after strong Q3 results",
                    summary="Net profit rises 12%.",
                    published_at=BASE_NOW - timedelta(hours=1),
                )
            ])
        })
        with self.client(
            providers="et_markets", cooldown=60, fetcher=fetcher, clock=clock
        ) as (client, service):
            status_before = client.get("/api/news/status", headers=DASH).json()
            self.assertEqual(status_before["enabled_provider_ids"], ["et_markets"])
            enabled = next(item for item in status_before["providers"] if item["provider_id"] == "et_markets")
            self.assertTrue(enabled["enabled"])
            self.assertEqual(enabled["health"], "idle")

            refresh = client.post("/api/news/refresh", headers=DASH)
            self.assertEqual(refresh.status_code, 200, refresh.text)
            self.assertEqual(refresh.headers.get("cache-control"), "no-store")
            payload = refresh.json()
            self.assertEqual(payload["run"]["status"], "ok")
            self.assertEqual(payload["run"]["trigger"], "dashboard")
            self.assertEqual(payload["run"]["inserted_count"], 1)
            self.assertEqual(payload["run"]["error_count"], 0)
            self.assertEqual(payload["status"]["counts"]["events"], 1)
            self.assertFalse(payload["status"]["cooldown"]["in_progress"])
            self.assertGreater(payload["status"]["cooldown"]["remaining_seconds"], 0)
            self.assertEqual(len(fetcher.calls), 1)

            # Second refresh immediately hits global cooldown with Retry-After.
            cooled = client.post("/api/news/refresh", headers=DASH)
            self.assertEqual(cooled.status_code, 429, cooled.text)
            self.assertEqual(cooled.headers.get("retry-after"), "60")
            self.assertIn("cooling down", cooled.json()["detail"])
            self.assertEqual(len(fetcher.calls), 1)

            # After global cooldown but inside provider interval -> skipped run.
            clock.advance(seconds=61)
            skipped = client.post("/api/news/refresh", headers=DASH)
            self.assertEqual(skipped.status_code, 200, skipped.text)
            skipped_payload = skipped.json()
            self.assertEqual(skipped_payload["run"]["status"], "cooldown")
            self.assertEqual(skipped_payload["run"]["providers"][0]["status"], "skipped_cooldown")
            self.assertEqual(len(fetcher.calls), 1)

            # Concurrent refresh (lock held) maps to 409 Conflict.
            self.assertTrue(service._refresh_lock.acquire(blocking=False))
            try:
                conflict = client.post("/api/news/refresh", headers=DASH)
            finally:
                service._refresh_lock.release()
            self.assertEqual(conflict.status_code, 409)
            self.assertIn("already in progress", conflict.json()["detail"])

            # Provider errors are reported in the run and reflected in status.
            clock.now = BASE_NOW + timedelta(seconds=301)
            fetcher.payloads["et_markets"] = ProviderFetchError(
                "rate_limited", "Slow down.", status_code=429, retry_after_seconds=90
            )
            failed = client.post("/api/news/refresh", headers=DASH)
            self.assertEqual(failed.status_code, 200, failed.text)
            failed_payload = failed.json()
            self.assertEqual(failed_payload["run"]["status"], "error")
            self.assertEqual(failed_payload["run"]["providers"][0]["error_code"], "rate_limited")
            provider = next(
                item for item in failed_payload["status"]["providers"]
                if item["provider_id"] == "et_markets"
            )
            self.assertEqual(provider["health"], "backoff")
            self.assertEqual(provider["last_error"], "Slow down.")
            self.assertEqual(provider["cooldown_remaining_seconds"], 90)

    # ------------------------------------------------------------ import endpoint
    def test_import_endpoint_authorization_validation_audit_and_duplicates(self):
        clock = MutableClock()
        with self.client(providers="none", clock=clock) as (client, service):
            unauthorized = client.post(
                "/api/news/import",
                json={
                    "source_label": "Notes",
                    "authorization_note": "note",
                    "records": [{"title": "Headline"}],
                },
                headers=JSON_HEADERS,
            )
            self.assertEqual(unauthorized.status_code, 403)
            self.assertIn("authorized=true", unauthorized.json()["detail"])
            self.assertEqual(client.get("/api/news/status", headers=DASH).json()["counts"]["events"], 0)

            for payload in (
                {"authorized": True, "authorization_note": "note", "records": [{"title": "x"}]},
                {"authorized": True, "source_label": "Notes", "records": [{"title": "x"}]},
                {"authorized": True, "source_label": "Notes", "authorization_note": "note"},
                {"authorized": True, "source_label": "Notes", "authorization_note": "note", "records": []},
                {"authorized": True, "source_label": "Notes", "authorization_note": "note", "records": "bad"},
            ):
                with self.subTest(payload=payload):
                    response = client.post("/api/news/import", json=payload, headers=JSON_HEADERS)
                    self.assertEqual(response.status_code, 422, response.text)

            valid = {
                "authorized": True,
                "source_label": "Operator notes",
                "authorization_note": "Public filing manually entered by operator.",
                "records": [
                    {
                        "title": "<b>Reliance Industries</b> shares jump 5% after strong Q3 results",
                        "summary": "<p>Net profit rises 12%.</p><script>alert(1)</script>",
                        "url": "https://example.com/r1?utm_source=manual",
                        "published_at": "2026-12-28T20:00:00+05:30",
                        "external_id": "manual-r1",
                    },
                    {
                        "title": "Reliance Industries shares jump 5% after strong Q3 results",
                        "summary": "Syndicated duplicate headline.",
                        "url": "https://example.com/r1-copy",
                        "published_at": "2026-12-28T20:05:00+05:30",
                        "external_id": "manual-r1-copy",
                    },
                    {"summary": "Missing title", "url": "https://example.com/no-title"},
                ],
            }
            response = client.post("/api/news/import", json=valid, headers=JSON_HEADERS)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            payload = response.json()
            audit = payload["import"]
            self.assertTrue(audit["import_id"].startswith("ni_"))
            self.assertEqual(audit["imported_at"], "2026-12-28T16:00:00+00:00")
            self.assertEqual(audit["source_label"], "Operator notes")
            self.assertEqual(audit["format"], "json")
            self.assertEqual(audit["submitted_count"], 3)
            self.assertEqual(audit["accepted_count"], 2)
            self.assertEqual(audit["duplicate_count"], 1)
            self.assertEqual(audit["rejected_count"], 1)
            self.assertEqual(audit["summary"]["rejected_details"][0]["reason"], "missing_title")
            self.assertFalse(payload["calibrated_probability"])
            self.assertEqual(payload["counts"]["events"], 2)
            self.assertEqual(len(payload["disclosures"]), 5)

            feed = client.get("/api/news/feed", headers=DASH).json()
            self.assertEqual(feed["total"], 1)
            event = feed["events"][0]
            self.assertEqual(event["title"], "Reliance Industries shares jump 5% after strong Q3 results")
            self.assertEqual(event["summary"], "Net profit rises 12%.")
            self.assertEqual(event["url"], "https://example.com/r1")
            self.assertEqual(event["published_at"], "2026-12-28T14:30:00+00:00")
            self.assertEqual(event["first_observed_at"], "2026-12-28T16:00:00+00:00")
            self.assertEqual(event["provider_id"], "authorized_import")
            self.assertEqual(event["fetched_via"], "import")
            all_feed = client.get(
                "/api/news/feed", params={"include_duplicates": "true"}, headers=DASH
            ).json()
            self.assertEqual(all_feed["total"], 2)
            duplicate = next(item for item in all_feed["events"] if item["is_duplicate"])
            self.assertEqual(duplicate["duplicate_of"], event["event_id"])
            self.assertEqual(duplicate["duplicate_reason"], "same_title_key")

            detail = client.get(f"/api/news/events/{event['event_id']}", headers=DASH).json()
            self.assertEqual(detail["duplicate_count"], 1)
            self.assertEqual(detail["duplicates"][0]["event_id"], duplicate["event_id"])
            self.assertEqual(detail["correction_count"], 0)

            # CSV import through 'content' and duplicate/unchanged idempotency.
            clock.advance(minutes=10)
            csv_response = client.post(
                "/api/news/import",
                json={
                    "authorized": True,
                    "source_label": "CSV notes",
                    "authorization_note": "Operator exported a CSV.",
                    "content": "title,url,published_at\nTCS wins large order from global bank,https://example.com/tcs,2026-12-28T20:15:00+05:30\n",
                },
                headers=JSON_HEADERS,
            )
            self.assertEqual(csv_response.status_code, 200, csv_response.text)
            self.assertEqual(csv_response.json()["import"]["format"], "csv")
            self.assertEqual(csv_response.json()["import"]["accepted_count"], 1)
            self.assertEqual(csv_response.json()["import"]["imported_at"], "2026-12-28T16:10:00+00:00")
            self.assertEqual(client.get("/api/news/feed", headers=DASH).json()["total"], 2)
            status = client.get("/api/news/status", headers=DASH).json()
            self.assertEqual(len(status["recent_imports"]), 2)
            self.assertEqual(status["last_import"]["import_id"], csv_response.json()["import"]["import_id"])
            self.assertEqual(status["last_run"], None)

            repeat = client.post("/api/news/import", json=valid, headers=JSON_HEADERS)
            self.assertEqual(repeat.status_code, 200)
            self.assertEqual(repeat.json()["import"]["summary"]["unchanged"], 2)

    def test_import_cooldown_and_authorization_errors_are_json(self):
        with self.client(providers="none") as (client, service):
            with patch.object(service, "import_records", side_effect=__import__("backend.news.service", fromlist=["NewsAuthorizationError"]).NewsAuthorizationError("Operator authorization required.")):
                response = client.post(
                    "/api/news/import",
                    json={
                        "authorized": True,
                        "source_label": "x",
                        "authorization_note": "y",
                        "records": [{"title": "z"}],
                    },
                    headers=JSON_HEADERS,
                )
            self.assertEqual(response.status_code, 403)
            self.assertEqual(response.json()["detail"], "Operator authorization required.")


if __name__ == "__main__":
    unittest.main()
