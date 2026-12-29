"""Offline tests for the isolated SQLite news journal."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from backend.news.text import title_dedupe_key, url_dedupe_key
from backend.persistence.news_journal import NewsJournal
from backend.persistence.news_schema import SCHEMA_VERSION


def make_payload(
    event_id: str = "nw_1",
    *,
    title: str = "Reliance Industries shares jump 5% after strong Q3 results",
    summary: str = "Net profit rises 12% to Rs 5,000 crore.",
    url: str = "https://example.com/a",
    content_hash: str = "hash-1",
    published_at: str = "2026-12-28T15:00:00+00:00",
    first_observed_at: str = "2026-12-28T15:05:00+00:00",
    sentiment: str = "positive",
    sentiment_score: float = 0.7,
    category: str = "earnings",
    is_duplicate: bool = False,
    duplicate_of: str | None = None,
    duplicate_reason: str | None = None,
) -> dict:
    return {
        "event_id": event_id,
        "provider_id": "et_markets",
        "source_name": "Economic Times",
        "source_url": "https://example.com/rss",
        "external_id": event_id,
        "url": url,
        "title": title,
        "summary": summary,
        "published_at": published_at,
        "published_at_raw": published_at,
        "first_observed_at": first_observed_at,
        "content_hash": content_hash,
        "title_key": title_dedupe_key(title),
        "url_key": url_dedupe_key(url),
        "is_duplicate": is_duplicate,
        "duplicate_of": duplicate_of,
        "duplicate_reason": duplicate_reason,
        "scope": "company",
        "category": category,
        "sentiment": sentiment,
        "sentiment_score": sentiment_score,
        "materiality": 0.8,
        "relevance": 0.92,
        "heuristic_confidence": 0.75,
        "primary_symbol": "RELIANCE",
        "sectors": ["energy"],
        "classification": {"category": category, "ruleset": "news-rules-v1"},
        "score": {"event": {"signed_score": 51.5}},
        "explanations": {"classification": {"category": {"selected": category}}},
        "source_meta": {"attribution": "Economic Times"},
        "fetched_via": "provider",
    }


def make_match(symbol: str = "RELIANCE", confidence: float = 0.92) -> dict:
    return {
        "symbol": symbol,
        "confidence": confidence,
        "match_type": "company_phrase",
        "matched_text": "Reliance Industries",
        "review_required": False,
        "explanation": {"rule": "company_phrase"},
    }


class NewsJournalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.journal = NewsJournal(self.root / "news" / "news.sqlite3")

    def test_schema_creation_is_idempotent_and_versioned(self):
        self.assertEqual(self.journal.schema_version(), SCHEMA_VERSION)
        with self.journal.connect() as db:
            tables = {
                row["name"]
                for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            }
            user_version = db.execute("PRAGMA user_version").fetchone()[0]
        self.assertEqual(user_version, SCHEMA_VERSION)
        self.assertTrue({
            "news_meta", "news_events", "news_symbol_matches", "news_corrections",
            "news_providers", "news_ingest_runs", "news_imports",
        }.issubset(tables))
        # Re-opening the same file keeps the schema and data.
        reopened = NewsJournal(self.root / "news" / "news.sqlite3")
        self.assertEqual(reopened.schema_version(), SCHEMA_VERSION)
        self.assertEqual(reopened.counts()["events"], 0)

    def test_newer_unsupported_schema_version_is_rejected(self):
        path = self.root / "future.sqlite3"
        connection = sqlite3.connect(path)
        connection.execute("CREATE TABLE news_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        connection.execute(
            "INSERT INTO news_meta(key, value) VALUES('schema_version', ?)",
            (str(SCHEMA_VERSION + 1),),
        )
        connection.commit()
        connection.close()
        with self.assertRaises(RuntimeError):
            NewsJournal(path).schema_version()

    def test_insert_unchanged_update_and_correction_snapshot(self):
        first = self.journal.save_event(
            make_payload(), [make_match()], observed_at="2026-12-28T15:05:00+00:00"
        )
        self.assertEqual(first["action"], "inserted")
        self.assertFalse(first["corrected"])

        # Same content hash: only observation timestamps advance.
        unchanged = self.journal.save_event(
            {"event_id": "nw_1", "content_hash": "hash-1"},
            observed_at="2026-12-28T16:05:00+00:00",
        )
        self.assertEqual(unchanged["action"], "unchanged")
        stored = self.journal.get_event("nw_1")
        self.assertEqual(stored["first_observed_at"], "2026-12-28T15:05:00+00:00")
        self.assertEqual(stored["last_observed_at"], "2026-12-28T16:05:00+00:00")
        self.assertEqual(stored["corrections"], [])

        # Changed content appends a correction with before/after snapshots.
        revised = make_payload(
            content_hash="hash-2",
            title="Reliance Industries shares fall after weak Q3 results",
            summary="Net loss widens.",
            sentiment="negative",
            sentiment_score=-0.72,
        )
        updated = self.journal.save_event(
            revised, [make_match("RELIANCE", 0.9)], observed_at="2026-12-28T17:00:00+00:00"
        )
        self.assertEqual(updated["action"], "updated")
        self.assertTrue(updated["corrected"])
        self.assertIn("title", updated["changed_fields"])
        self.assertIn("sentiment", updated["changed_fields"])
        self.assertIn("matches", updated["changed_fields"])
        stored = self.journal.get_event("nw_1")
        self.assertEqual(stored["title"], revised["title"])
        self.assertEqual(stored["sentiment_score"], -0.72)
        self.assertEqual(stored["first_observed_at"], "2026-12-28T15:05:00+00:00")
        self.assertEqual(len(stored["corrections"]), 1)
        correction = stored["corrections"][0]
        self.assertEqual(correction["observed_at"], "2026-12-28T17:00:00+00:00")
        changes = correction["changes"]
        self.assertEqual(changes["before"]["title"], make_payload()["title"])
        self.assertEqual(changes["after"]["title"], revised["title"])
        self.assertEqual(changes["before"]["sentiment"], "positive")
        self.assertEqual(changes["after"]["sentiment"], "negative")
        self.assertEqual(changes["before"]["matches"][0]["confidence"], 0.92)
        self.assertEqual(changes["after"]["matches"][0]["confidence"], 0.9)

    def test_duplicates_are_retained_and_excluded_from_primary_queries(self):
        primary = self.journal.save_event(
            make_payload("nw_primary"),
            [make_match()],
            observed_at="2026-12-28T15:05:00+00:00",
        )
        self.assertEqual(primary["action"], "inserted")
        duplicate = make_payload(
            "nw_duplicate",
            title="Syndicated copy of the same headline",
            url="https://other.example/copy",
            content_hash="hash-dup",
            is_duplicate=True,
            duplicate_of="nw_primary",
            duplicate_reason="title_match",
        )
        result = self.journal.save_event(
            duplicate, [], observed_at="2026-12-28T15:10:00+00:00"
        )
        self.assertEqual(result["action"], "inserted")
        self.assertTrue(result["is_duplicate"])

        counts = self.journal.counts(now_iso="2026-12-28T16:00:00+00:00")
        self.assertEqual(counts["events"], 2)
        self.assertEqual(counts["primary_events"], 1)
        self.assertEqual(counts["duplicate_events"], 1)
        self.assertEqual(counts["matched_primary_events"], 1)
        self.assertEqual(counts["symbols_matched"], 1)
        self.assertEqual(counts["primary_events_24h"], 1)

        default_feed = self.journal.query_events()
        self.assertEqual(default_feed["total"], 1)
        self.assertEqual(default_feed["events"][0]["event_id"], "nw_primary")
        all_rows = self.journal.query_events(include_duplicates=True)
        self.assertEqual(all_rows["total"], 2)
        self.assertEqual(
            {row["event_id"] for row in all_rows["events"]},
            {"nw_primary", "nw_duplicate"},
        )

        primary_detail = self.journal.get_event("nw_primary")
        self.assertEqual(len(primary_detail["duplicates"]), 1)
        self.assertEqual(primary_detail["duplicates"][0]["event_id"], "nw_duplicate")
        self.assertEqual(
            self.journal.event_for_source("et_markets", "nw_duplicate")["duplicate_of"],
            "nw_primary",
        )
        self.assertEqual(
            self.journal.find_duplicate_candidates(
                title_dedupe_key(make_payload()["title"]), ""
            )[0]["event_id"],
            "nw_primary",
        )
        self.assertEqual(
            self.journal.find_duplicate_candidates(
                title_dedupe_key(make_payload()["title"]),
                "",
                exclude_event_id="nw_primary",
            ),
            [],
        )
        self.assertEqual(
            self.journal.find_duplicate_candidates("", duplicate["url_key"]),
            [],
        )

    def test_query_filters_ordering_and_pagination(self):
        self.journal.save_event(
            make_payload(
                "nw_1",
                title="Reliance Q3 earnings",
                url="https://example.com/1",
                content_hash="h1",
                published_at="2026-12-28T10:00:00+00:00",
                first_observed_at="2026-12-28T10:01:00+00:00",
            ),
            [make_match("RELIANCE")],
            observed_at="2026-12-28T10:01:00+00:00",
        )
        self.journal.save_event(
            make_payload(
                "nw_2",
                title="TCS order win",
                url="https://example.com/2",
                content_hash="h2",
                category="orders_contracts",
                sentiment="neutral",
                sentiment_score=0.0,
                published_at="2026-12-28T12:00:00+00:00",
                first_observed_at="2026-12-28T12:01:00+00:00",
            ),
            [make_match("TCS", 0.86)],
            observed_at="2026-12-28T12:01:00+00:00",
        )
        self.assertEqual(self.journal.query_events(symbol="TCS")["total"], 1)
        self.assertEqual(self.journal.query_events(category="earnings")["total"], 1)
        self.assertEqual(self.journal.query_events(sentiment="neutral")["total"], 1)
        self.assertEqual(self.journal.query_events(provider_id="et_markets")["total"], 2)
        self.assertEqual(self.journal.query_events(provider_id="mint_markets")["total"], 0)
        self.assertEqual(self.journal.query_events(scope="company")["total"], 2)
        self.assertEqual(
            self.journal.query_events(since="2026-12-28T11:00:00+00:00")["total"], 1
        )
        self.assertEqual(
            self.journal.query_events(until="2026-12-28T11:00:00+00:00")["total"], 1
        )
        self.assertEqual(
            self.journal.query_events(as_of="2026-12-28T11:00:00+00:00")["total"], 1
        )
        ordered = self.journal.query_events()
        self.assertEqual([row["event_id"] for row in ordered["events"]], ["nw_2", "nw_1"])
        paged = self.journal.query_events(limit=1, offset=1)
        self.assertEqual(paged["total"], 2)
        self.assertEqual([row["event_id"] for row in paged["events"]], ["nw_1"])
        self.assertEqual(paged["limit"], 1)
        self.assertEqual(paged["offset"], 1)

    def test_research_query_filters_immutable_first_observation_and_attaches_future_corrections(self):
        self.journal.save_event(
            make_payload("nw_1", content_hash="h1", first_observed_at="2026-12-28T10:00:00+00:00"),
            [make_match()],
            observed_at="2026-12-28T10:00:00+00:00",
        )
        revised = make_payload(
            "nw_1",
            content_hash="h2",
            title="Corrected headline",
            first_observed_at="2026-12-28T10:00:00+00:00",
        )
        self.journal.save_event(
            revised, [make_match()], observed_at="2026-12-28T12:00:00+00:00"
        )
        self.journal.save_event(
            make_payload("nw_2", content_hash="h3", first_observed_at="2026-12-28T13:00:00+00:00"),
            [],
            observed_at="2026-12-28T13:00:00+00:00",
        )
        before = self.journal.research_events(as_of="2026-12-28T11:00:00+00:00")
        self.assertEqual([event["event_id"] for event in before], ["nw_1"])
        self.assertEqual(before[0]["title"], "Corrected headline")
        self.assertEqual(len(before[0]["future_corrections"]), 1)
        self.assertEqual(
            before[0]["future_corrections"][0]["changes"]["before"]["title"],
            make_payload()["title"],
        )
        after = self.journal.research_events(as_of="2026-12-28T13:30:00+00:00")
        self.assertEqual({event["event_id"] for event in after}, {"nw_1", "nw_2"})
        self.assertEqual(
            next(event for event in after if event["event_id"] == "nw_1")["future_corrections"],
            [],
        )

    def test_prune_events_cascades_and_respects_first_observed_cutoff(self):
        self.journal.save_event(
            make_payload("nw_old", first_observed_at="2026-08-01T10:00:00+00:00"),
            [make_match()],
            observed_at="2026-12-28T10:00:00+00:00",
        )
        self.journal.save_event(
            make_payload("nw_old", content_hash="h2", first_observed_at="2026-08-01T10:00:00+00:00"),
            [make_match()],
            observed_at="2026-08-02T10:00:00+00:00",
        )
        self.journal.save_event(
            make_payload("nw_new", content_hash="h3", first_observed_at="2026-12-01T10:00:00+00:00"),
            [],
            observed_at="2026-12-01T10:00:00+00:00",
        )
        removed = self.journal.prune_events(cutoff_iso="2026-09-01T00:00:00+00:00")
        self.assertEqual(removed, 1)
        self.assertEqual(
            {row["event_id"] for row in self.journal.query_events()["events"]},
            {"nw_new"},
        )
        with self.journal.connect() as db:
            remaining_matches = db.execute("SELECT COUNT(*) FROM news_symbol_matches").fetchone()[0]
            remaining_corrections = db.execute("SELECT COUNT(*) FROM news_corrections").fetchone()[0]
        self.assertEqual(remaining_matches, 0)
        self.assertEqual(remaining_corrections, 0)

    def test_provider_state_runs_and_import_audit_roundtrip(self):
        self.journal.record_provider_failure(
            "et_markets",
            at="2026-12-28T15:00:00+00:00",
            status_code=429,
            error="rate limited",
            next_allowed_at="2026-12-28T15:05:00+00:00",
            run_id="nr_1",
        )
        state = self.journal.provider_state("et_markets")
        self.assertEqual(state["consecutive_failures"], 1)
        self.assertEqual(state["last_error"], "rate limited")
        self.assertEqual(state["last_status"], 429)
        self.journal.record_provider_failure(
            "et_markets",
            at="2026-12-28T15:05:00+00:00",
            status_code=None,
            error="timeout",
            next_allowed_at="2026-12-28T15:15:00+00:00",
            run_id="nr_2",
        )
        self.assertEqual(self.journal.provider_state("et_markets")["consecutive_failures"], 2)
        self.journal.record_provider_success(
            "et_markets",
            at="2026-12-28T15:15:00+00:00",
            http_status=200,
            etag='"v1"',
            last_modified="Mon, 28 Dec 2026 15:00:00 GMT",
            next_allowed_at="2026-12-28T15:20:00+00:00",
            item_count=4,
            rejected_count=1,
            truncated_count=2,
            run_id="nr_3",
        )
        state = self.journal.provider_state("et_markets")
        self.assertEqual(state["consecutive_failures"], 0)
        self.assertIsNone(state["last_error"])
        self.assertEqual(state["last_status"], 200)
        self.assertEqual(state["item_count"] if "item_count" in state else state["last_item_count"], 4)
        self.assertEqual(state["last_rejected_count"], 1)
        self.assertEqual(state["last_truncated_count"], 2)
        self.assertEqual(state["etag"], '"v1"')
        # Preserve cached validators on 304.
        self.journal.record_provider_success(
            "et_markets",
            at="2026-12-28T15:20:00+00:00",
            http_status=304,
            etag=None,
            last_modified=None,
            next_allowed_at="2026-12-28T15:25:00+00:00",
            item_count=0,
            rejected_count=0,
            truncated_count=0,
            run_id="nr_4",
            preserve_cache_headers=True,
        )
        state = self.journal.provider_state("et_markets")
        self.assertEqual(state["etag"], '"v1"')
        self.assertEqual(state["last_modified"], "Mon, 28 Dec 2026 15:00:00 GMT")
        self.assertEqual(state["last_status"], 304)
        # Without preservation, validators are replaced.
        self.journal.record_provider_success(
            "et_markets",
            at="2026-12-28T15:25:00+00:00",
            http_status=200,
            etag=None,
            last_modified=None,
            next_allowed_at="2026-12-28T15:30:00+00:00",
            item_count=0,
            rejected_count=0,
            truncated_count=0,
            run_id="nr_5",
        )
        self.assertIsNone(self.journal.provider_state("et_markets")["etag"])

        for index in range(3):
            self.journal.record_ingest_run({
                "run_id": f"nr_{index}",
                "started_at": f"2026-12-28T15:0{index}:00+00:00",
                "finished_at": f"2026-12-28T15:0{index}:10+00:00",
                "trigger": "dashboard",
                "status": "ok",
                "providers": [{"provider_id": "et_markets", "status": "ok"}],
                "fetched_count": index,
                "inserted_count": index,
                "updated_count": 0,
                "unchanged_count": 0,
                "duplicate_count": 0,
                "rejected_count": 0,
                "error_count": 0,
                "summary": {"note": "ok"},
            })
        latest = self.journal.latest_ingest_run()
        self.assertEqual(latest["run_id"], "nr_2")
        self.assertEqual(latest["fetched_count"], 2)
        self.assertEqual(latest["providers"][0]["status"], "ok")
        self.assertEqual(len(self.journal.list_ingest_runs(limit=2)), 2)

        self.journal.record_import({
            "import_id": "ni_1",
            "imported_at": "2026-12-28T16:00:00+00:00",
            "source_label": "Operator notes",
            "authorization_note": "Public filing",
            "format": "json",
            "content_sha256": "abc",
            "submitted_count": 2,
            "accepted_count": 1,
            "duplicate_count": 0,
            "rejected_count": 1,
            "summary": {"rejected_details": [{"row": 1, "reason": "missing_title"}]},
        })
        imports = self.journal.list_imports(limit=1)
        self.assertEqual(imports[0]["import_id"], "ni_1")
        self.assertEqual(imports[0]["source_label"], "Operator notes")
        self.assertEqual(imports[0]["summary"]["rejected_details"][0]["reason"], "missing_title")


if __name__ == "__main__":
    unittest.main()
