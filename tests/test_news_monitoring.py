"""Offline tests for alerts, reports, quality labels, trading research and APIs."""

from __future__ import annotations

import copy
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from backend.core.market_time import IST, UTC
from backend.news import NewsRecordNotFound
from backend.news.alerts import AlertService, validate_alert_preferences
from backend.news.config import NewsSettings
from backend.news.providers import ProviderFetchError
from backend.news.quality import HIDDEN_PREDICTION_FIELDS, QualityService
from backend.news.reports import ReportService, _html_report, _markdown_report
from backend.news.service import NewsNotFound, NewsService
from backend.news.trading_research import TradingResearchService, validate_windows
from backend.persistence.news_journal import NewsJournal
from backend.persistence.news_schema import SCHEMA_V1, SCHEMA_VERSION
from report_api import app
from tests.news_helpers import FakeFetcher, MutableClock, fetch_result, make_item

DASH = {"X-Night-Trader-Dashboard": "1", "Origin": "http://localhost"}
JSON_HEADERS = dict(DASH, **{"Content-Type": "application/json"})


def utc(year: int, month: int, day: int, hour: int, minute: int = 0, second: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, second, tzinfo=UTC)


def ist(year: int, month: int, day: int, hour: int, minute: int = 0) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=IST).astimezone(UTC)


class MonitoringTestCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db_path = self.root / "news" / "news.sqlite3"
        self.journal = NewsJournal(self.db_path)

    def make_service(self, *, clock=None, fetcher=None, providers=("et_markets",)):
        clock = clock or MutableClock()
        settings = NewsSettings(
            db_path=self.db_path,
            enabled_provider_ids=tuple(providers),
            refresh_cooldown_seconds=0,
            scheduler_poll_seconds=30,
            scheduler_lease_seconds=120,
        )
        service = NewsService(
            self.journal,
            settings,
            fetcher=fetcher or FakeFetcher(),
            now_fn=clock,
        )
        return service, clock

    def import_records(self, service, records):
        return service.import_records({
            "authorized": True,
            "source_label": "Monitoring fixture",
            "authorization_note": "Operator-authorized test fixture.",
            "records": records,
        })


class SchemaMigrationTests(MonitoringTestCase):
    def test_version_one_database_migrates_in_place_and_keeps_rows(self):
        legacy_path = self.root / "legacy.sqlite3"
        connection = sqlite3.connect(legacy_path)
        for statement in SCHEMA_V1.split(";"):
            if statement.strip():
                connection.execute(statement)
        connection.execute(
            "INSERT INTO news_meta(key, value) VALUES('schema_version', '1')"
        )
        connection.execute(
            "INSERT INTO news_meta(key, value) VALUES('legacy_marker', 'keep-me')"
        )
        connection.execute(
            """INSERT INTO news_events
               (event_id, provider_id, source_name, external_id, title, published_at,
                first_observed_at, last_observed_at, last_updated_at, content_hash,
                created_at, updated_at)
               VALUES ('nw_legacy', 'et_markets', 'ET', 'legacy', 'Legacy row',
                       '2026-12-28T01:00:00+00:00', '2026-12-28T01:05:00+00:00',
                       '2026-12-28T01:05:00+00:00', '2026-12-28T01:05:00+00:00', 'hash',
                       '2026-12-28T01:05:00+00:00', '2026-12-28T01:05:00+00:00')"""
        )
        connection.execute("PRAGMA user_version = 1")
        connection.commit()
        connection.close()

        migrated = NewsJournal(legacy_path)
        self.assertEqual(migrated.schema_version(), SCHEMA_VERSION)
        with migrated.connect() as db:
            marker = db.execute(
                "SELECT value FROM news_meta WHERE key = 'legacy_marker'"
            ).fetchone()["value"]
            tables = {
                row["name"]
                for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            user_version = db.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(marker, "keep-me")
        self.assertEqual(user_version, 2)
        self.assertTrue({
            "news_scheduler_state", "news_scheduler_settings", "news_scheduler_runs",
            "news_provider_permissions", "news_alerts", "news_alert_preferences",
            "news_reports", "news_quality_labels",
        }.issubset(tables))
        legacy = migrated.get_event("nw_legacy", include_duplicates=True)
        self.assertEqual(legacy["title"], "Legacy row")
        self.assertEqual(migrated.alert_counts()["total"], 0)
        self.assertFalse(migrated.scheduler_state()["enabled"])


class AlertTests(MonitoringTestCase):
    def test_concurrent_alert_evaluations_keep_one_dedupe_row(self):
        journal = NewsJournal(self.db_path)
        journal.schema_version()
        barrier = Barrier(4)
        draft = {"dedupe_key": "concurrent-fixture", "alert_type": "provider_failure"}

        def record(_):
            barrier.wait(timeout=10)
            return journal.upsert_alert(draft, now="2026-12-29T03:00:00+00:00")

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(record, range(4)))
        self.assertEqual(sum(result["created"] for result in results), 1)
        self.assertEqual(len({result["alert_id"] for result in results}), 1)
        self.assertEqual(max(result["occurrence_count"] for result in results), 4)

    def setUp(self):
        super().setUp()
        self.clock = MutableClock(utc(2026, 12, 28, 16, 30))
        self.service, _ = self.make_service(clock=self.clock)
        self.service.alerts.update_preferences({
            "min_materiality": 0.0,
            "min_impact_score": 1.0,
            "high_severity_impact_score": 50.0,
        })

    def seed_conflicting_reliance(self):
        response = self.import_records(self.service, [
            {
                "title": "Reliance Industries shares jump 5% after strong Q3 results",
                "summary": "Net profit rises 12%.",
                "url": "https://example.com/positive",
                "published_at": "2026-12-28T15:00:00+00:00",
                "external_id": "positive-1",
            },
            {
                "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
                "summary": "Regulator orders fine of Rs 2 crore.",
                "url": "https://example.com/negative",
                "published_at": "2026-12-28T15:30:00+00:00",
                "external_id": "negative-1",
            },
        ])
        return response

    def test_import_creates_dashboard_alerts_with_dedupe_and_conflict_flags(self):
        response = self.seed_conflicting_reliance()
        evaluation = response["alert_evaluation"]
        self.assertTrue(evaluation["evaluated"])
        self.assertGreaterEqual(evaluation["created_count"], 1)
        listing = self.service.list_alerts()
        self.assertEqual(listing["external_notifications"], "disabled_dashboard_only")
        self.assertTrue(listing["read_only"])
        types = {alert["alert_type"] for alert in listing["alerts"]}
        self.assertIn("high_impact_event", types)
        self.assertIn("symbol_conflict", types)
        conflict = next(
            alert for alert in listing["alerts"] if alert["alert_type"] == "symbol_conflict"
        )
        self.assertEqual(conflict["symbol"], "RELIANCE")
        self.assertTrue(conflict["evidence"]["conflict_detected"])
        self.assertIn("occurrence_count", conflict)
        original_count = self.service.alert_counts()["counts"]["total"]

        # Re-evaluating refreshes the same deduped rows and increments occurrences.
        clock_advance = MutableClock(utc(2026, 12, 28, 16, 45))
        self.service._now = clock_advance
        second = self.service.alerts.evaluate(as_of=clock_advance())
        self.assertEqual(second["created_count"], 0)
        self.assertEqual(second["updated_count"], original_count)
        self.assertEqual(self.service.alert_counts()["counts"]["total"], original_count)
        refreshed = {alert["alert_type"]: alert for alert in self.service.list_alerts()["alerts"]}
        self.assertEqual(
            refreshed["symbol_conflict"]["occurrence_count"],
            conflict["occurrence_count"] + 1,
        )

        # Acknowledgement survives later duplicate suppression.
        ack = self.service.update_alert_status(conflict["alert_id"], "acknowledged")
        self.assertEqual(ack["alert"]["status"], "acknowledged")
        self.assertIsNotNone(ack["alert"]["acknowledged_at"])
        clock_advance.advance(minutes=5)
        self.service.alerts.evaluate(as_of=clock_advance())
        listed = self.service.list_alerts(status="acknowledged")["alerts"]
        self.assertEqual([item["alert_id"] for item in listed], [conflict["alert_id"]])

        dismissed = self.service.update_alert_status(conflict["alert_id"], "dismissed")
        self.assertEqual(dismissed["alert"]["status"], "dismissed")
        self.assertIsNotNone(dismissed["alert"]["dismissed_at"])
        reopened = self.service.update_alert_status(conflict["alert_id"], "unread")
        self.assertEqual(reopened["alert"]["status"], "unread")
        self.assertIsNone(reopened["alert"]["acknowledged_at"])
        self.assertIsNone(reopened["alert"]["dismissed_at"])
        with self.assertRaises(NewsRecordNotFound):
            self.service.update_alert_status("na_missing", "acknowledged")
        with self.assertRaises(NewsRecordNotFound):
            self.service.alerts.set_status("na_missing", "acknowledged")

    def test_alert_filters_preferences_and_watchlist(self):
        self.seed_conflicting_reliance()
        listing = self.service.list_alerts(alert_type="symbol_conflict", symbol="RELIANCE-EQ")
        self.assertEqual(listing["count"], 1)
        self.assertEqual(listing["filters"]["symbol"], "RELIANCE")
        self.assertEqual(listing["filters"]["alert_type"], "symbol_conflict")
        with self.assertRaises(ValueError):
            self.service.list_alerts(status="open")
        with self.assertRaises(ValueError):
            self.service.list_alerts(severity="critical")
        with self.assertRaises(ValueError):
            self.service.list_alerts(symbol="bad symbol!")

        invalid = [
            {"unknown": 1},
            {"enabled": "yes"},
            {"min_impact_score": 0.0},
            {"high_severity_impact_score": 5.0, "min_impact_score": 10.0},
            {"conflict_min_event_count": 1},
            {"scan_window_hours": 999},
            {"watched_symbols": "RELIANCE"},
            {"max_scan_events": 2},
            {"max_alerts_per_scan": 0},
        ]
        for payload in invalid:
            with self.subTest(payload=payload):
                with self.assertRaises(ValueError):
                    validate_alert_preferences(payload)
                with self.assertRaises(ValueError):
                    self.service.update_alert_preferences(payload)

        updated = self.service.update_alert_preferences({
            "watched_symbols": ["reliance-eq", " INFY ", "reliance"],
            "muted_symbols": ["tcs"],
            "min_materiality": 0.1,
        })
        self.assertEqual(updated["preferences"]["watched_symbols"], ["INFY", "RELIANCE"])
        self.assertEqual(updated["preferences"]["muted_symbols"], ["TCS"])
        self.assertFalse(updated["read_only"])

        # New symbol outside watchlist is not alerted, muted symbol is suppressed.
        before = self.service.alert_counts()["counts"]["total"]
        self.import_records(self.service, [
            {
                "title": "TCS wins large order from global bank",
                "summary": "Order worth Rs 1,200 crore.",
                "url": "https://example.com/tcs",
                "published_at": "2026-12-28T15:50:00+00:00",
                "external_id": "tcs-1",
            },
        ])
        self.assertEqual(self.service.alert_counts()["counts"]["total"], before)

        disabled = self.service.update_alert_preferences({"enabled": False})
        self.assertFalse(disabled["preferences"]["enabled"])
        result = self.service.alerts.evaluate()
        self.assertFalse(result["enabled"])
        self.assertEqual(result["created_count"], 0)

    def test_provider_failures_create_deduplicated_high_severity_alerts(self):
        provider = {
            "provider_id": "et_markets",
            "name": "Economic Times Markets",
            "status": "error",
            "status_code": 403,
            "error_code": "http_403",
            "error": "Provider refused automated access.",
            "next_allowed_at": "2026-12-28T17:00:00+00:00",
            "retry_after_seconds": 1800,
        }
        created = self.service.alerts.record_provider_failures([provider], at=self.clock())
        self.assertEqual(len(created), 1)
        self.assertTrue(created[0]["created"])
        self.assertEqual(created[0]["alert_type"], "provider_failure")
        self.assertEqual(created[0]["severity"], "high")
        self.assertEqual(created[0]["evidence"]["status_code"], 403)
        repeated = self.service.alerts.record_provider_failures([provider], at=self.clock())
        self.assertEqual(len(repeated), 1)
        self.assertFalse(repeated[0]["created"])
        self.assertEqual(repeated[0]["occurrence_count"], 2)
        self.assertEqual(self.service.journal.list_alerts(alert_type="provider_failure")[0]["occurrence_count"], 2)

        self.service.update_alert_preferences({"provider_alerts_enabled": False})
        self.assertEqual(self.service.alerts.record_provider_failures([provider], at=self.clock()), [])

    def test_refresh_failure_creates_provider_alert_through_service(self):
        failing = FakeFetcher({
            "et_markets": ProviderFetchError(
                "http_503", "Provider unavailable.", status_code=503
            )
        })
        clock = MutableClock(utc(2026, 12, 28, 17, 0))
        service, _ = self.make_service(clock=clock, fetcher=failing)
        result = service.refresh()
        self.assertEqual(result["run"]["status"], "error")
        self.assertEqual(result["alert_evaluation"]["provider_alerts_recorded"], 1)
        alerts = service.journal.list_alerts(alert_type="provider_failure")
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0]["severity"], "medium")


class ReportTests(MonitoringTestCase):
    def test_markdown_escapes_existing_backslashes_and_markup(self):
        from backend.news.reports import _md

        self.assertEqual(
            _md(r"\[click\](https://example.com) | <b> &copy;"),
            r"\\\[click\\\](https://example.com) \| &lt;b&gt; &amp;copy;",
        )

    def setUp(self):
        super().setUp()
        self.clock = MutableClock(utc(2026, 12, 29, 1, 5))
        self.service, _ = self.make_service(clock=self.clock)
        self.positive = self.import_records(self.service, [{
            "title": "Reliance Industries shares jump 5% after strong Q3 results",
            "summary": "Net profit rises 12% & \"margins\" beat estimates.",
            "url": "https://example.com/reliance-positive",
            "published_at": "2026-12-29T01:00:00+00:00",
            "external_id": "reliance-positive",
        }])
        self.clock.now = utc(2026, 12, 29, 2, 0, 5)
        self.import_records(self.service, [{
            "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
            "summary": "Regulator orders fine of Rs 2 crore.",
            "url": "https://example.com/reliance-negative",
            "published_at": "2026-12-29T01:30:00+00:00",
            "external_id": "reliance-negative",
        }])

    def seed_future_observed_and_correction(self):
        # Observed after the historical report cutoff but published before it.
        self.clock.now = utc(2026, 12, 29, 2, 5)
        self.import_records(self.service, [{
            "title": "TCS wins large order from global bank",
            "summary": "Order worth Rs 1,200 crore.",
            "url": "https://example.com/tcs",
            "published_at": "2026-12-29T01:45:00+00:00",
            "external_id": "tcs-later-observed",
        }])
        self.clock.now = utc(2026, 12, 29, 3, 0, 5)
        self.import_records(self.service, [{
            "title": "Reliance Industries shares fall 8% after weak Q3 results",
            "summary": "Net profit declines 12% and misses estimates.",
            "url": "https://example.com/reliance-positive",
            "published_at": "2026-12-29T01:00:00+00:00",
            "external_id": "reliance-positive",
        }])

    def test_premarket_intraday_eod_reports_are_structured_and_escaped(self):
        self.seed_future_observed_and_correction()
        self.clock.now = utc(2026, 12, 29, 3, 5)
        report = self.service.reports.generate(
            "eod",
            as_of=utc(2026, 12, 29, 3, 0),
            trigger="manual",
            window_hours=6,
        )
        self.assertEqual(report["report_type"], "eod")
        self.assertEqual(report["session_date"], "2026-12-29")
        payload = report["payload"]
        self.assertTrue(payload["look_ahead_safe"])
        self.assertFalse(payload["triggers_provider_requests"])
        self.assertTrue(payload["read_only_source"])
        self.assertEqual(payload["trigger"], "manual")
        self.assertEqual(payload["window_hours"], 6.0)
        self.assertEqual(payload["counts"]["events"], 3)
        self.assertEqual(payload["counts"]["positive"], 2)
        self.assertEqual(payload["counts"]["negative"], 1)
        self.assertEqual(payload["counts"]["symbols_matched"], 2)
        symbols = {item["symbol"]: item for item in payload["symbols"]}
        self.assertEqual(set(symbols), {"RELIANCE", "TCS"})
        self.assertTrue(symbols["RELIANCE"]["conflict_detected"])
        self.assertEqual([item["symbol"] for item in payload["conflicts"]], ["RELIANCE"])
        self.assertEqual(
            payload["integration"],
            "research_context_only_not_connected_to_strategy_or_execution",
        )
        self.assertIn("Disclosures", report["markdown"])
        self.assertTrue(report["markdown"].startswith("# End-of-day news report"))
        self.assertIn("Reliance Industries shares jump 5%", report["markdown"])
        self.assertNotIn("Reliance Industries shares fall 8%", report["markdown"])
        later_report = self.service.reports.generate(
            "eod",
            as_of=utc(2026, 12, 29, 3, 5),
            trigger="manual",
            window_hours=6,
            persist=False,
        )
        self.assertIn("Reliance Industries shares fall 8%", later_report["markdown"])
        self.assertNotIn("Reliance Industries shares jump 5%", later_report["markdown"])
        self.assertTrue(any('"margins"' in item["summary"] for item in payload["top_events"]))
        self.assertTrue(report["html"].startswith("<!doctype html>"))
        self.assertNotIn("<script", report["html"])
        self.assertIn("Point-in-time", report["markdown"])

        # Direct rendering escapes hostile stored text in both HTML and Markdown.
        tampered = copy.deepcopy(payload)
        tampered["title"] = '<script>alert(1)</script> A & B "Report"'
        tampered["top_events"][0]["title"] = '<img src=x onerror=alert(1)> Reliance & "quoted"'
        escaped_html = _html_report(tampered)
        escaped_md = _markdown_report(tampered)
        self.assertNotIn("<script>alert(1)</script>", escaped_html)
        self.assertNotIn("<img src=x", escaped_html)
        self.assertIn("&lt;script&gt;", escaped_html)
        self.assertIn("&amp;", escaped_html)
        self.assertIn("&quot;quoted&quot;", escaped_html)
        self.assertNotIn("<script>alert(1)</script>", escaped_md)
        self.assertNotIn("<img src=x", escaped_md)
        self.assertIn("&lt;img src=x", escaped_md)
        self.assertIn("A &amp; B", escaped_md)

        # Listing/filtering/history and latest lookup.
        listing = self.service.list_reports(report_type="eod", session_date="2026-12-29")
        self.assertEqual(listing["count"], 1)
        self.assertNotIn("html", listing["reports"][0])
        self.assertEqual(self.service.latest_report(report_type="eod")["report_id"], report["report_id"])
        detail = self.service.get_report(report["report_id"])
        self.assertEqual(detail["html"], report["html"])
        self.assertTrue(detail["read_only"])
        self.assertEqual(self.service.status()["latest_reports"]["eod"]["report_id"], report["report_id"])
        with self.assertRaises(NewsNotFound):
            self.service.get_report("nrp_missing")
        with self.assertRaises(NewsNotFound):
            self.service.latest_report(report_type="premarket")

    def test_report_point_in_time_excludes_later_observations_and_reconstructs_corrections(self):
        self.seed_future_observed_and_correction()
        self.clock.now = utc(2026, 12, 29, 3, 5)
        historical = self.service.reports.generate(
            "premarket",
            as_of=utc(2026, 12, 29, 2, 2),
            window_hours=24,
        )
        payload = historical["payload"]
        self.assertEqual(payload["window_end"], "2026-12-29T02:02:00+00:00")
        titles = [event["title"] for event in payload["top_events"]]
        self.assertEqual(len(titles), 2)
        self.assertIn("Reliance Industries shares jump 5% after strong Q3 results", titles)
        self.assertNotIn("Reliance Industries shares fall 8% after weak Q3 results", titles)
        self.assertNotIn("TCS wins large order from global bank", titles)
        by_title_events = {event["title"]: event for event in payload["top_events"]}
        self.assertEqual(
            by_title_events["Reliance Industries shares jump 5% after strong Q3 results"]["corrections_applied"],
            1,
        )
        for event in payload["top_events"]:
            self.assertEqual(event["report_as_of"], "2026-12-29T02:02:00+00:00")
        self.assertEqual(payload["as_of"], "2026-12-29T02:02:00+00:00")

        corrected = self.service.reports.generate(
            "eod",
            as_of=utc(2026, 12, 29, 3, 1),
            window_hours=6,
        )
        corrected_titles = {event["title"]: event for event in corrected["payload"]["top_events"]}
        self.assertIn("Reliance Industries shares fall 8% after weak Q3 results", corrected_titles)
        self.assertIn("TCS wins large order from global bank", corrected_titles)
        corrected_event = corrected_titles["Reliance Industries shares fall 8% after weak Q3 results"]
        self.assertEqual(corrected_event["corrections_applied"], 0)
        self.assertEqual(corrected_event["sentiment"], "negative")

    def test_report_validation_and_no_network_requests(self):
        fetcher = FakeFetcher({})
        clock = MutableClock(utc(2026, 12, 29, 3, 0))
        isolated_journal = NewsJournal(self.root / "isolated" / "news.sqlite3")
        self.journal = isolated_journal
        service, _ = self.make_service(clock=clock, fetcher=fetcher)
        service.journal = isolated_journal
        for report_type in ("", "open", "closing"):
            with self.assertRaises(ValueError):
                service.reports.generate(report_type)
        with self.assertRaises(ValueError):
            service.reports.generate("eod", as_of=utc(2026, 12, 29, 4, 0))
        with self.assertRaises(ValueError):
            service.reports.generate("eod", as_of="2026-12-29T03:00:00")
        with self.assertRaises(ValueError):
            service.reports.generate("eod", window_hours=0.5)
        with self.assertRaises(ValueError):
            service.reports.generate("eod", window_hours=721)
        with self.assertRaises(ValueError):
            service.reports.generate("eod", market_open_time="25:99")
        with self.assertRaises(ValueError):
            service.list_reports(report_type="bad")
        for bad_date in ("2026-12-29T03:00:00", "29-12-2026", "2026-13-01"):
            with self.subTest(bad_date=bad_date):
                with self.assertRaises(ValueError):
                    service.list_reports(session_date=bad_date)
        empty = service.reports.generate("intraday", as_of=utc(2026, 12, 29, 2, 30), persist=False)
        self.assertFalse(empty["persisted"])
        self.assertEqual(empty["payload"]["counts"]["events"], 0)
        long_report = service.reports.generate("eod", window_hours=720, persist=False)
        self.assertEqual(long_report["payload"]["window_hours"], 720)
        self.assertIn("No visible primary events", empty["markdown"])
        self.assertEqual(fetcher.calls, [])
        self.assertEqual(service.list_reports()["count"], 0)


class QualityTests(MonitoringTestCase):
    def setUp(self):
        super().setUp()
        self.clock = MutableClock(utc(2026, 12, 28, 16, 30))
        self.service, _ = self.make_service(clock=self.clock)
        self.import_records(self.service, [
            {
                "title": "Reliance Industries shares jump 5% after strong Q3 results",
                "summary": "Net profit rises 12%.",
                "url": "https://example.com/quality-1",
                "published_at": "2026-12-28T15:00:00+00:00",
                "external_id": "quality-1",
            },
            {
                "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
                "summary": "Regulator orders fine of Rs 2 crore.",
                "url": "https://example.com/quality-2",
                "published_at": "2026-12-28T15:10:00+00:00",
                "external_id": "quality-2",
            },
        ])
        self.events = self.service.feed(limit=10)["events"]

    def test_queue_hides_all_algorithm_predictions(self):
        queue = self.service.quality_queue(labeler="alice", limit=10)
        self.assertTrue(queue["algorithm_predictions_hidden"])
        self.assertEqual(queue["count"], 2)
        self.assertEqual(queue["pending_count"], 2)
        self.assertEqual(queue["hidden_prediction_fields"], list(HIDDEN_PREDICTION_FIELDS))
        allowed = {
            "event_id", "provider_id", "source_name", "url", "source_url", "title",
            "summary", "published_at", "published_at_inferred", "published_at_clamped",
            "first_observed_at", "fetched_via",
        }
        for event in queue["events"]:
            self.assertTrue(set(event).issubset(allowed))
            for hidden in HIDDEN_PREDICTION_FIELDS:
                self.assertNotIn(hidden, event)
        with self.assertRaises(ValueError):
            self.service.quality_queue(labeler="")

    def test_independent_label_submission_metrics_and_validation(self):
        empty = self.service.quality_evaluation()
        self.assertFalse(empty["metrics_available"])
        self.assertEqual(empty["eligible_label_count"], 0)
        self.assertIsNone(empty["metrics"])
        self.assertEqual(empty["stored_label_count"], 0)

        queue = self.service.quality_queue(labeler="alice")["events"]
        by_title = {event["title"]: event for event in queue}
        positive_event = by_title["Reliance Industries shares jump 5% after strong Q3 results"]
        negative_event = by_title["SEBI imposes penalty on Reliance Industries for disclosure lapses"]
        raw_positive = self.service.journal.get_event(positive_event["event_id"])
        raw_negative = self.service.journal.get_event(negative_event["event_id"])

        invalid_payloads = [
            {"event_id": "bad", "labeler": "alice", "human_sentiment": "positive",
             "human_category": "earnings", "human_materiality": 0.5,
             "independent_confirmed": True},
        ]
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(NewsRecordNotFound):
                    self.service.submit_quality_label(payload)
        base = {
            "event_id": positive_event["event_id"],
            "labeler": "alice",
            "human_sentiment": "positive",
            "human_category": "earnings",
            "human_materiality": 0.7,
            "independent_confirmed": True,
        }
        for field, value in (
            ("labeler", ""),
            ("human_sentiment", "bullish"),
            ("human_category", "unknown"),
            ("human_materiality", 1.5),
            ("human_materiality", True),
            ("independent_confirmed", False),
        ):
            payload = dict(base)
            payload[field] = value
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    self.service.submit_quality_label(payload)

        first = self.service.submit_quality_label({
            **base,
            "human_sentiment": raw_positive["sentiment"],
            "human_category": raw_positive["category"],
            "human_materiality": raw_positive["materiality"],
            "notes": "Clearly positive results.",
        })
        label = first["label"]
        self.assertTrue(first["algorithm_predictions_revealed"])
        self.assertEqual(label["labeler"], "alice")
        self.assertEqual(label["algorithm_sentiment"], raw_positive["sentiment"])
        self.assertTrue(first["agreement"]["sentiment_match"])
        self.assertEqual(first["pending_count"], 1)
        queue_after = self.service.quality_queue(labeler="alice")
        self.assertEqual(queue_after["count"], 1)
        self.assertEqual(queue_after["pending_count"], 1)
        self.assertEqual(self.service.quality_queue(labeler="bob")["count"], 2)

        # Re-labeling updates human fields but preserves the original algorithm snapshot.
        relabel = self.service.submit_quality_label({
            **base,
            "human_sentiment": "neutral",
            "human_category": raw_positive["category"],
            "human_materiality": raw_positive["materiality"],
        })
        self.assertEqual(relabel["label"]["label_id"], label["label_id"])
        self.assertEqual(relabel["label"]["algorithm_sentiment"], raw_positive["sentiment"])
        self.assertEqual(relabel["label"]["human_sentiment"], "neutral")
        self.assertFalse(relabel["agreement"]["sentiment_match"])

        # Second independent label agrees with the stored algorithm prediction.
        second = self.service.submit_quality_label({
            "event_id": negative_event["event_id"],
            "labeler": "alice",
            "human_sentiment": raw_negative["sentiment"],
            "human_category": raw_negative["category"],
            "human_materiality": raw_negative["materiality"],
            "independent_confirmed": True,
        })
        self.assertTrue(second["agreement"]["sentiment_match"])

        # A stored non-independent row is excluded from metrics.
        self.service.journal.save_quality_label({
            "event_id": positive_event["event_id"],
            "labeler": "legacy",
            "labeled_at": "2026-12-28T16:20:00+00:00",
            "human_sentiment": "positive",
            "human_category": "earnings",
            "human_materiality": 0.7,
            "notes": "",
            "independent_confirmed": False,
            "ruleset": "test",
            "score_method": "test",
            "algorithm_sentiment": raw_positive["sentiment"],
            "algorithm_category": raw_positive["category"],
            "algorithm_materiality": raw_positive["materiality"],
            "algorithm_relevance": 0.5,
            "algorithm_confidence": 0.5,
            "algorithm_created_at": raw_positive["created_at"],
        })
        evaluation = self.service.quality_evaluation()
        self.assertTrue(evaluation["metrics_available"])
        self.assertEqual(evaluation["stored_label_count"], 3)
        self.assertEqual(evaluation["eligible_label_count"], 2)
        self.assertEqual(evaluation["excluded_non_independent_count"], 1)
        self.assertEqual(evaluation["distinct_labelers"], ["alice"])
        self.assertTrue(evaluation["small_sample_warning"])
        sentiment_metrics = evaluation["metrics"]["sentiment"]
        self.assertEqual(sentiment_metrics["label_count"], 2)
        self.assertEqual(sentiment_metrics["correct"], 1)
        self.assertEqual(sentiment_metrics["accuracy"], 0.5)
        self.assertIn("confusion_matrix", sentiment_metrics)
        self.assertIn("positive", sentiment_metrics["per_class"])
        category_metrics = evaluation["metrics"]["category"]
        self.assertEqual(category_metrics["accuracy"], 1.0)
        self.assertEqual(category_metrics["macro_f1"], 1.0)
        materiality_metrics = evaluation["metrics"]["materiality"]
        self.assertEqual(materiality_metrics["mae"], 0.0)
        labels = self.service.quality_labels(limit=10)
        self.assertEqual(labels["count"], 3)
        self.assertTrue(labels["read_only"])


class TradingResearchTests(MonitoringTestCase):
    def setUp(self):
        super().setUp()
        self.clock = MutableClock(utc(2026, 12, 29, 1, 0, 5))
        self.service, _ = self.make_service(clock=self.clock)
        self.import_records(self.service, [{
            "title": "Reliance Industries shares jump 5% after strong Q3 results",
            "summary": "Net profit rises 12%.",
            "url": "https://example.com/trade-positive",
            "published_at": "2026-12-29T01:00:00+00:00",
            "external_id": "trade-positive",
        }])
        self.clock.now = utc(2026, 12, 29, 2, 0, 5)
        self.import_records(self.service, [{
            "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
            "summary": "Regulator orders fine of Rs 2 crore.",
            "url": "https://example.com/trade-negative",
            "published_at": "2026-12-29T01:50:00+00:00",
            "external_id": "trade-negative",
        }])

    def test_decision_window_is_point_in_time_and_isolated(self):
        service = self.service
        early = service.trading_research_context(
            "RELIANCE-EQ",
            decision_time="2026-12-29T01:30:00+00:00",
            phase="pre_entry",
        )
        self.assertEqual(early["interface"], "isolated_trading_research_v1")
        self.assertEqual(early["symbol"], "RELIANCE")
        self.assertTrue(early["look_ahead_safe"])
        self.assertTrue(early["advisory_context_only"])
        self.assertFalse(early["connected_to_strategy_or_paper"])
        self.assertFalse(early["paper_state_accessed"])
        self.assertFalse(early["strategy_state_accessed"])
        self.assertTrue(early["fixture_validated"])
        self.assertTrue(early["triggers_provider_requests"] is False)
        self.assertEqual(early["event_count"], 1)
        self.assertEqual(early["events"][0]["title"], "Reliance Industries shares jump 5% after strong Q3 results")
        self.assertEqual(early["events"][0]["event_age_hours"], 0.4986)
        self.assertEqual(early["events"][0]["effective_time"], "2026-12-29T01:00:05+00:00")
        self.assertTrue(early["events"][0]["look_ahead_safe"])
        self.assertGreater(early["events"][0]["impact_score"], 0.0)
        self.assertEqual(early["decision_context"]["event_count"], 1)

        later = service.trading_research_context(
            "RELIANCE",
            decision_time="2026-12-29T02:30:00+00:00",
            phase="during_position",
        )
        self.assertEqual(later["event_count"], 2)
        self.assertEqual(later["decision_context"]["positive_event_count"], 1)
        self.assertEqual(later["decision_context"]["negative_event_count"], 1)
        self.assertTrue(later["decision_context"]["conflict_detected"])
        self.assertEqual(later["decision_context"]["oldest_event_age_hours"], 1.4986)
        self.assertEqual(later["decision_context"]["newest_event_age_hours"], 0.4986)
        self.assertFalse(later["decision_context"]["calibrated_probability"])

        # Short pre-exit window excludes older events; window_hours overrides.
        pre_exit = service.trading_research_context(
            "RELIANCE",
            decision_time="2026-12-29T02:30:00+00:00",
            phase="pre_exit",
            pre_exit_hours=0.5,
        )
        self.assertEqual(pre_exit["event_count"], 1)
        self.assertEqual(pre_exit["window_hours"], 0.5)
        self.assertEqual(pre_exit["events"][0]["sentiment"], "negative")
        narrow = service.trading_research_context(
            "RELIANCE",
            decision_time=utc(2026, 12, 29, 2, 30),
            phase="pre_entry",
            window_hours=1.0,
            limit=1,
        )
        self.assertEqual(narrow["event_count"], 1)
        self.assertEqual(narrow["window_hours"], 1.0)
        self.assertFalse(narrow["events_truncated"])
        limited = service.trading_research_context(
            "RELIANCE",
            decision_time="2026-12-29T02:30:00+00:00",
            limit=1,
        )
        self.assertEqual(limited["event_count"], 2)
        self.assertEqual(len(limited["events"]), 1)
        self.assertTrue(limited["events_truncated"])
        self.assertEqual(limited["windows"]["pre_exit_hours"], 6.0)

        empty = service.trading_research_context(
            "INFY", decision_time="2026-12-29T02:30:00+00:00"
        )
        self.assertEqual(empty["event_count"], 0)
        self.assertIsNone(empty["decision_context"]["oldest_event_age_hours"])

    def test_corrections_and_validation(self):
        self.clock.now = utc(2026, 12, 29, 3, 0, 5)
        self.import_records(self.service, [{
            "title": "Reliance Industries shares fall 8% after weak Q3 results",
            "summary": "Net profit declines 12% and misses estimates.",
            "url": "https://example.com/trade-positive",
            "published_at": "2026-12-29T01:00:00+00:00",
            "external_id": "trade-positive",
        }])
        before = self.service.trading_research_context(
            "RELIANCE", decision_time="2026-12-29T02:30:00+00:00"
        )
        before_titles = {event["title"]: event for event in before["events"]}
        original = before_titles["Reliance Industries shares jump 5% after strong Q3 results"]
        self.assertEqual(original["corrections_applied"], 1)
        after = self.service.trading_research_context(
            "RELIANCE", decision_time="2026-12-29T03:05:00+00:00"
        )
        after_titles = {event["title"]: event for event in after["events"]}
        corrected = after_titles["Reliance Industries shares fall 8% after weak Q3 results"]
        self.assertEqual(corrected["corrections_applied"], 0)
        self.assertEqual(corrected["sentiment"], "negative")

        self.assertEqual(validate_windows(), {
            "pre_entry": 24.0,
            "during_position": 24.0,
            "pre_exit": 6.0,
        })
        for kwargs in (
            {"pre_entry_hours": 0.1},
            {"during_position_hours": 721},
            {"pre_exit_hours": "nan"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    validate_windows(**kwargs)
        with self.assertRaises(ValueError):
            self.service.trading_research_context(
                "RELIANCE", decision_time="2026-12-29T02:30:00", phase="pre_entry"
            )
        with self.assertRaises(ValueError):
            self.service.trading_research_context(
                "RELIANCE", decision_time="2026-12-29T02:30:00+00:00", phase="after_close"
            )
        with self.assertRaises(ValueError):
            self.service.trading_research_context(
                "RELIANCE", decision_time="not-a-timestamp"
            )
        with self.assertRaises(ValueError):
            self.service.trading_research_context(
                "bad symbol!", decision_time="2026-12-29T02:30:00+00:00"
            )
        with self.assertRaises(ValueError):
            self.service.trading_research_context(
                "RELIANCE", decision_time="2026-12-29T02:30:00+00:00", window_hours=0.1
            )


class MonitoringApiTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.news_root = self.root / "news"

    @contextmanager
    def client(self, *, providers="none", clock=None, fetcher=None):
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
            "NIGHT_TRADER_NEWS_REFRESH_COOLDOWN_SECONDS": "0",
            "NIGHT_TRADER_NEWS_AI_ENABLED": "0",
            "NIGHT_TRADER_NEWS_SCHEDULER_POLL_SECONDS": "300",
        }
        with patch("report_api.DashboardPaper", return_value=paper), \
                patch("report_api.DashboardKotak", return_value=broker), \
                patch("report_api.ResearchJournal", return_value=Mock()), \
                patch.dict(os.environ, env):
            with TestClient(
                app, base_url="http://localhost", client=("127.0.0.1", 40000)
            ) as client:
                service = app.state.news_service
                if clock is not None:
                    service._now = clock
                if fetcher is not None:
                    service.fetcher = fetcher
                yield client, service

    def import_fixture(self, client, records):
        return client.post(
            "/api/news/import",
            json={
                "authorized": True,
                "source_label": "API monitoring fixture",
                "authorization_note": "Operator-authorized test import.",
                "records": records,
            },
            headers=JSON_HEADERS,
        )

    def test_new_routes_require_dashboard_auth_and_no_store(self):
        with self.client() as (client, _service):
            get_routes = (
                "/api/news/permissions",
                "/api/news/scheduler",
                "/api/news/alerts",
                "/api/news/alerts/counts",
                "/api/news/alerts/preferences",
                "/api/news/reports",
                "/api/news/quality/evaluation",
                "/api/news/quality/labels",
                "/api/news/quality/queue?labeler=alice",
                "/api/news/trading-research/context?symbol=RELIANCE&decision_time=2026-12-29T03:00:00%2B00:00",
            )
            for route in get_routes:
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
            post_routes = (
                "/api/news/scheduler/settings",
                "/api/news/scheduler/activate",
                "/api/news/scheduler/pause",
                "/api/news/scheduler/resume",
                "/api/news/scheduler/disable",
                "/api/news/scheduler/tick",
                "/api/news/alerts/preferences",
                "/api/news/alerts/evaluate",
                "/api/news/reports/generate",
                "/api/news/quality/labels",
            )
            for route in post_routes:
                with self.subTest(route=route):
                    self.assertEqual(client.post(route, json={}).status_code, 403)
                    self.assertEqual(
                        client.post(route, json={}, headers={"X-Night-Trader-Dashboard": "1"}).status_code,
                        403,
                    )
            self.assertEqual(
                client.post(
                    "/api/news/scheduler/activate",
                    content=b"{}",
                    headers=dict(DASH, **{"Content-Type": "text/plain"}),
                ).status_code,
                415,
            )

    def test_end_to_end_monitoring_flow(self):
        clock = MutableClock(ist(2026, 12, 29, 8, 35))
        with self.client(providers="none", clock=clock) as (client, _service):
            status = client.get("/api/news/status", headers=DASH).json()
            self.assertFalse(status["scheduler"]["enabled"])
            self.assertEqual(status["scheduler"]["health"], "disabled")
            self.assertEqual(status["scheduler"]["external_notifications"], "disabled_dashboard_only")
            self.assertEqual(len(status["permissions"]["providers"]), 8)
            self.assertEqual(status["latest_reports"], {"premarket": None, "intraday": None, "eod": None})
            self.assertEqual(
                status["integrations"]["trading_research_interface"],
                "isolated_read_only_not_connected_to_strategy_or_paper",
            )

            permissions = client.get("/api/news/permissions", headers=DASH).json()
            self.assertTrue(permissions["read_only"])
            self.assertFalse(permissions["collection_gate"]["eligible"])
            self.assertFalse(permissions["scheduled_collection_ready"])
            self.assertEqual(permissions["verified_live_collection_provider_ids"], [])
            self.assertTrue(all(not p["live_collection_allowed"] for p in permissions["providers"]))

            # Scheduler controls, validation and error mapping.
            self.assertEqual(
                client.post("/api/news/scheduler/activate", json={}, headers=JSON_HEADERS).status_code,
                422,
            )
            self.assertEqual(
                client.post(
                    "/api/news/scheduler/settings",
                    json={"refresh_interval_minutes": 1},
                    headers=JSON_HEADERS,
                ).status_code,
                422,
            )
            self.assertEqual(
                client.post("/api/news/scheduler/pause", json={}, headers=JSON_HEADERS).status_code,
                409,
            )
            activated = client.post(
                "/api/news/scheduler/activate",
                json={"confirmed": True, "operator": "alice"},
                headers=JSON_HEADERS,
            )
            self.assertEqual(activated.status_code, 200, activated.text)
            self.assertTrue(activated.json()["enabled"])
            self.assertTrue(activated.json()["active"])
            paused = client.post(
                "/api/news/scheduler/pause",
                json={"operator": "alice", "reason": "test pause"},
                headers=JSON_HEADERS,
            )
            self.assertEqual(paused.status_code, 200)
            self.assertTrue(paused.json()["paused"])
            resumed = client.post(
                "/api/news/scheduler/resume",
                json={"operator": "alice"},
                headers=JSON_HEADERS,
            )
            self.assertEqual(resumed.status_code, 200)
            self.assertFalse(resumed.json()["paused"])
            settings = client.post(
                "/api/news/scheduler/settings",
                json={"refresh_interval_minutes": 30, "eod_time_ist": "16:00"},
                headers=JSON_HEADERS,
            )
            self.assertEqual(settings.status_code, 200)
            self.assertEqual(settings.json()["settings"]["refresh_interval_minutes"], 30)
            self.assertEqual(settings.json()["settings"]["eod_time_ist"], "16:00")

            # Alert preferences and import-driven evaluation.
            prefs = client.post(
                "/api/news/alerts/preferences",
                json={"min_materiality": 0.0, "min_impact_score": 1.0},
                headers=JSON_HEADERS,
            )
            self.assertEqual(prefs.status_code, 200, prefs.text)
            self.assertEqual(prefs.json()["preferences"]["min_impact_score"], 1.0)
            self.assertEqual(
                client.post(
                    "/api/news/alerts/preferences",
                    json={"unknown": True},
                    headers=JSON_HEADERS,
                ).status_code,
                422,
            )
            imported = self.import_fixture(client, [{
                "title": "Reliance Industries shares jump 5% after strong Q3 results",
                "summary": "Net profit rises 12%.",
                "url": "https://example.com/api-positive",
                "published_at": "2026-12-29T02:30:00+00:00",
                "external_id": "api-positive",
            }, {
                "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
                "summary": "Regulator orders fine of Rs 2 crore.",
                "url": "https://example.com/api-negative",
                "published_at": "2026-12-29T02:40:00+00:00",
                "external_id": "api-negative",
            }])
            self.assertEqual(imported.status_code, 200, imported.text)
            self.assertTrue(imported.json()["alert_evaluation"]["evaluated"])
            self.assertGreaterEqual(imported.json()["alert_evaluation"]["created_count"], 1)
            alerts = client.get("/api/news/alerts", headers=DASH).json()
            self.assertGreaterEqual(len(alerts["alerts"]), 1)
            alert_id = alerts["alerts"][0]["alert_id"]
            for action, expected in (
                ("ack", "acknowledged"),
                ("dismiss", "dismissed"),
                ("reopen", "unread"),
            ):
                response = client.post(f"/api/news/alerts/{alert_id}/{action}", headers=DASH)
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["alert"]["status"], expected)
            self.assertEqual(client.post("/api/news/alerts/na_missing/ack", headers=DASH).status_code, 404)
            evaluated = client.post("/api/news/alerts/evaluate", headers=JSON_HEADERS)
            self.assertEqual(evaluated.status_code, 200)
            self.assertTrue(evaluated.json()["evaluated"])
            counts = client.get("/api/news/alerts/counts", headers=DASH).json()
            self.assertTrue(counts["read_only"])
            self.assertEqual(counts["external_notifications"], "disabled_dashboard_only")
            self.assertGreaterEqual(counts["counts"]["total"], 1)

            # Reports generation, history, detail and errors.
            report_response = client.post(
                "/api/news/reports/generate",
                json={"report_type": "eod", "as_of": "2026-12-29T03:00:00+00:00"},
                headers=JSON_HEADERS,
            )
            self.assertEqual(report_response.status_code, 200, report_response.text)
            report = report_response.json()
            self.assertEqual(report["report_type"], "eod")
            self.assertEqual(report["session_date"], "2026-12-29")
            self.assertTrue(report["payload"]["look_ahead_safe"])
            self.assertIn("<html", report["html"])
            self.assertFalse(report["read_only"])
            reports_list = client.get(
                "/api/news/reports", params={"report_type": "eod", "session_date": "2026-12-29"},
                headers=DASH,
            ).json()
            self.assertEqual(reports_list["count"], 1)
            latest = client.get("/api/news/reports/latest", params={"report_type": "eod"}, headers=DASH)
            self.assertEqual(latest.status_code, 200)
            self.assertEqual(latest.json()["report_id"], report["report_id"])
            detail = client.get(f"/api/news/reports/{report['report_id']}", headers=DASH)
            self.assertEqual(detail.status_code, 200)
            self.assertEqual(detail.json()["markdown"], report["markdown"])
            self.assertEqual(client.get("/api/news/reports/nrp_missing", headers=DASH).status_code, 404)
            self.assertEqual(
                client.get("/api/news/reports/latest", params={"report_type": "premarket"}, headers=DASH).status_code,
                404,
            )
            self.assertEqual(
                client.post(
                    "/api/news/reports/generate",
                    json={"report_type": "invalid"},
                    headers=JSON_HEADERS,
                ).status_code,
                422,
            )
            self.assertEqual(
                client.get("/api/news/reports", params={"session_date": "bad"}, headers=DASH).status_code,
                422,
            )

            # Quality labeling flow.
            queue = client.get(
                "/api/news/quality/queue", params={"labeler": "alice"}, headers=DASH
            ).json()
            self.assertEqual(queue["count"], 2)
            self.assertTrue(queue["algorithm_predictions_hidden"])
            event_id = queue["events"][0]["event_id"]
            for hidden in HIDDEN_PREDICTION_FIELDS:
                self.assertNotIn(hidden, queue["events"][0])
            submitted = client.post(
                "/api/news/quality/labels",
                json={
                    "event_id": event_id,
                    "labeler": "alice",
                    "human_sentiment": "positive",
                    "human_category": "earnings",
                    "human_materiality": 0.75,
                    "independent_confirmed": True,
                },
                headers=JSON_HEADERS,
            )
            self.assertEqual(submitted.status_code, 200, submitted.text)
            self.assertTrue(submitted.json()["algorithm_predictions_revealed"])
            self.assertEqual(
                client.post(
                    "/api/news/quality/labels",
                    json={
                        "event_id": "nw_missing",
                        "labeler": "alice",
                        "human_sentiment": "positive",
                        "human_category": "earnings",
                        "human_materiality": 0.75,
                        "independent_confirmed": True,
                    },
                    headers=JSON_HEADERS,
                ).status_code,
                404,
            )
            self.assertEqual(
                client.post(
                    "/api/news/quality/labels",
                    json={"event_id": event_id, "labeler": "alice"},
                    headers=JSON_HEADERS,
                ).status_code,
                422,
            )
            evaluation = client.get("/api/news/quality/evaluation", headers=DASH).json()
            self.assertTrue(evaluation["metrics_available"])
            self.assertEqual(evaluation["eligible_label_count"], 1)
            labels = client.get("/api/news/quality/labels", headers=DASH).json()
            self.assertEqual(labels["count"], 1)

            # Isolated trading-research context endpoint.
            context = client.get(
                "/api/news/trading-research/context",
                params={
                    "symbol": "RELIANCE",
                    "decision_time": "2026-12-29T03:10:00+00:00",
                    "phase": "pre_entry",
                },
                headers=DASH,
            )
            self.assertEqual(context.status_code, 200, context.text)
            context_payload = context.json()
            self.assertTrue(context_payload["look_ahead_safe"])
            self.assertFalse(context_payload["connected_to_strategy_or_paper"])
            self.assertEqual(context_payload["event_count"], 2)
            self.assertEqual(
                client.get(
                    "/api/news/trading-research/context",
                    params={
                        "symbol": "RELIANCE",
                        "decision_time": "2026-12-29T03:10:00+00:00",
                        "phase": "invalid",
                    },
                    headers=DASH,
                ).status_code,
                422,
            )

            # Scheduler tick with no enabled providers records permission-blocked
            # refresh, succeeds without network calls, and writes reports/alerts runs.
            tick = client.post("/api/news/scheduler/tick", headers=JSON_HEADERS)
            self.assertEqual(tick.status_code, 200, tick.text)
            tick_payload = tick.json()
            self.assertTrue(tick_payload["executed"])
            self.assertFalse(tick_payload["triggers_provider_requests"])
            self.assertEqual(tick_payload["summary"]["refresh"]["status"], "permission_blocked")
            task_types = {task["task_type"] for task in tick_payload["tasks_run"]}
            self.assertIn("premarket_report", task_types)

            disabled = client.post(
                "/api/news/scheduler/disable",
                json={"operator": "alice"},
                headers=JSON_HEADERS,
            )
            self.assertEqual(disabled.status_code, 200)
            self.assertFalse(disabled.json()["enabled"])

    def test_verified_permission_lookup_remains_test_injected_only(self):
        # Production-created services never accept permission overrides from the API.
        with self.client(providers="et_markets") as (client, service):
            self.assertIsNone(service.scheduler._permission_lookup)
            self.assertIsNone(service._permission_lookup)
            permissions = client.get("/api/news/permissions", headers=DASH).json()
            self.assertFalse(permissions["collection_gate"]["eligible"])
            self.assertEqual(
                [item["provider_id"] for item in permissions["collection_gate"]["blocked_providers"]],
                ["et_markets"],
            )


if __name__ == "__main__":
    unittest.main()
