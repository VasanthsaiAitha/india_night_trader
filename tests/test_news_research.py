"""Offline tests for look-ahead-safe point-in-time news research."""

from __future__ import annotations

import copy
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from backend.news.research import (
    ResearchService,
    normalize_symbol,
    reconstruct_event_at,
)
from backend.persistence.news_journal import NewsJournal
from tests.news_helpers import BASE_NOW, FakeFetcher, MutableClock, fetch_result, make_item
from tests.test_news_persistence import make_match, make_payload
from tests.test_news_service import NewsServiceTestCase


class SymbolNormalizationTests(unittest.TestCase):
    def test_normalize_symbol_accepts_watchlist_notations(self):
        self.assertEqual(normalize_symbol("reliance"), "RELIANCE")
        self.assertEqual(normalize_symbol("RELIANCE-EQ"), "RELIANCE")
        self.assertEqual(normalize_symbol("itc.ns"), "ITC")
        self.assertEqual(normalize_symbol("TCS.BO"), "TCS")
        self.assertEqual(normalize_symbol("M&M-EQ"), "M&M")
        for value in ("", "   ", "bad symbol!", "TOO-LONG-SYMBOL-NAME-XYZ", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    normalize_symbol(value)  # type: ignore[arg-type]


class ReconstructionTests(unittest.TestCase):
    def test_reconstruct_event_reverts_multiple_corrections_without_mutating_source(self):
        event = {
            "event_id": "nw_1",
            "title": "Current title",
            "summary": "Current summary",
            "sentiment": "negative",
            "sentiment_score": -0.6,
            "sectors": ["energy", "banking"],
            "classification": {"category": "regulatory_legal"},
            "matches": [{"symbol": "RELIANCE", "confidence": 0.9}],
            "future_corrections": [
                {
                    "observed_at": "2026-12-28T17:00:00+00:00",
                    "changes": {
                        "before": {
                            "title": "Initial title",
                            "summary": "Initial summary",
                            "sentiment": "positive",
                            "sentiment_score": 0.5,
                            "sectors": ["energy"],
                            "classification": {"category": "earnings"},
                            "matches": [{"symbol": "TCS", "confidence": 0.86}],
                        },
                        "after": {"title": "Middle title"},
                    },
                },
                {
                    "observed_at": "2026-12-28T18:00:00+00:00",
                    "changes": {
                        "before": {
                            "title": "Middle title",
                            "summary": "Middle summary",
                            "sentiment": "neutral",
                            "sentiment_score": 0.0,
                            "sectors": ["energy", "technology"],
                            "classification": {"category": "general"},
                            "matches": [{"symbol": "INFY", "confidence": 0.92}],
                        },
                        "after": {"title": "Current title"},
                    },
                },
                # Malformed future correction is ignored safely.
                {"observed_at": "2026-12-28T19:00:00+00:00", "changes": "broken"},
            ],
        }
        original = copy.deepcopy(event)
        reconstructed, applied = reconstruct_event_at(event, "2026-12-28T17:30:00+00:00")
        self.assertEqual(applied, 1)
        self.assertEqual(reconstructed["title"], "Middle title")
        self.assertEqual(reconstructed["summary"], "Middle summary")
        self.assertEqual(reconstructed["sentiment"], "neutral")
        self.assertEqual(reconstructed["sectors"], ["energy", "technology"])
        self.assertEqual(reconstructed["classification"], {"category": "general"})
        self.assertEqual(reconstructed["matches"], [{"symbol": "INFY", "confidence": 0.92}])
        self.assertEqual(reconstructed["corrections_applied"], 1)
        self.assertNotIn("future_corrections", reconstructed)

        reconstructed_early, applied_early = reconstruct_event_at(
            event, "2026-12-28T16:30:00+00:00"
        )
        self.assertEqual(applied_early, 2)
        self.assertEqual(reconstructed_early["title"], "Initial title")
        self.assertEqual(reconstructed_early["summary"], "Initial summary")
        self.assertEqual(reconstructed_early["sentiment"], "positive")
        self.assertEqual(reconstructed_early["sectors"], ["energy"])
        self.assertEqual(reconstructed_early["classification"], {"category": "earnings"})
        self.assertEqual(reconstructed_early["matches"], [{"symbol": "TCS", "confidence": 0.86}])

        reconstructed_late, applied_late = reconstruct_event_at(
            event, "2026-12-28T19:30:00+00:00"
        )
        self.assertEqual(applied_late, 0)
        self.assertEqual(reconstructed_late["title"], "Current title")

        # Source event and nested objects are never mutated.
        self.assertEqual(event, original)
        self.assertIsNot(reconstructed_early["matches"], event["matches"])
        self.assertIsNot(reconstructed_early["classification"], event["classification"])
        self.assertIsNot(reconstructed_early["sectors"], event["sectors"])


class ResearchServiceTests(NewsServiceTestCase):
    def test_visibility_requires_publication_and_first_observation(self):
        start = BASE_NOW
        fetcher = FakeFetcher({
            "et_markets": fetch_result([
                make_item(
                    external_id="reliance",
                    url="https://example.com/reliance",
                    title="Reliance Industries shares jump 5% after strong Q3 results",
                    summary="Net profit rises 12%.",
                    published_at=start - timedelta(hours=1),
                ),
                make_item(
                    external_id="tcs",
                    url="https://example.com/tcs",
                    title="TCS wins large order from global bank",
                    summary="Order worth Rs 1,200 crore.",
                    published_at=start - timedelta(minutes=30),
                ),
            ])
        })
        service, _journal, clock = self.make_service(fetcher=fetcher, cooldown=0)
        service.refresh()
        service.feed()  # Warm read path; research calls below must stay read-only.
        calls_before_research = list(fetcher.calls)

        early = service.research.events(as_of="2026-12-28T15:30:00+00:00")
        self.assertEqual(early["count"], 0)
        self.assertEqual(early["total_matching"], 0)
        self.assertEqual(early["as_of"], "2026-12-28T15:30:00+00:00")
        self.assertTrue(early["look_ahead_safe"])
        self.assertTrue(early["read_only"])
        self.assertFalse(early["triggers_provider_requests"])
        self.assertIn("published_at <= as_of", early["guard"])
        self.assertIn("first_observed_at <= as_of", early["guard"])
        self.assertEqual(
            early["integration"],
            "research_context_only_not_connected_to_strategy_or_execution",
        )
        self.assertFalse(early["calibrated_probability"])
        self.assertTrue(early["disclosures"])
        self.assertEqual(fetcher.calls, calls_before_research)

        # Even at publication time, data not yet observed is not visible.
        between = service.research.events(as_of="2026-12-28T15:45:00+00:00")
        self.assertEqual(between["count"], 0)

        at_observation = service.research.events(as_of="2026-12-28T16:00:00+00:00")
        self.assertEqual(at_observation["count"], 2)
        self.assertEqual(at_observation["total_matching"], 2)
        self.assertEqual(
            at_observation["counts_by_symbol"], {"RELIANCE": 1, "TCS": 1}
        )
        self.assertEqual(
            at_observation["filters"],
            {
                "symbol": None,
                "category": None,
                "horizon_hours": None,
                "include_duplicates": False,
                "limit": 100,
            },
        )
        by_title = {event["title"]: event for event in at_observation["events"]}
        reliance = by_title["Reliance Industries shares jump 5% after strong Q3 results"]
        self.assertEqual(reliance["as_of"], "2026-12-28T16:00:00+00:00")
        self.assertTrue(reliance["look_ahead_safe"])
        self.assertTrue(reliance["visible_at_as_of"])
        self.assertEqual(reliance["corrections_applied"], 0)
        self.assertEqual(reliance["published_at"], "2026-12-28T15:00:00+00:00")
        self.assertEqual(reliance["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(reliance["effective_time"], "2026-12-28T16:00:00+00:00")
        # Never leak post-as_of ingestion metadata into research output.
        for key in ("external_id", "source_meta", "published_at_raw"):
            self.assertNotIn(key, reliance)
        self.assertEqual(reliance["symbols"][0]["symbol"], "RELIANCE")
        self.assertEqual(reliance["scores"]["as_of"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(reliance["scores"]["age_hours"], 0.0)
        self.assertEqual(reliance["scores"]["recency_decay"], 1.0)
        self.assertEqual(reliance["scores"]["event"]["visibility"], "visible")
        self.assertFalse(reliance["scores"]["calibrated_probability"])

        # Three hours later the score decays at the queried as_of, not at "now".
        later = service.research.events(as_of="2026-12-28T19:00:00+00:00")
        later_reliance = next(
            event for event in later["events"]
            if event["title"] == "Reliance Industries shares jump 5% after strong Q3 results"
        )
        self.assertEqual(later_reliance["scores"]["as_of"], "2026-12-28T19:00:00+00:00")
        self.assertEqual(later_reliance["scores"]["age_hours"], 3.0)
        expected_decay = round(0.5 ** (3.0 / 24.0), 6)
        self.assertAlmostEqual(later_reliance["scores"]["recency_decay"], expected_decay, places=6)
        expected_signed = round(
            100
            * later_reliance["sentiment_score"]
            * later_reliance["materiality"]
            * later_reliance["relevance"]
            * later_reliance["scores"]["recency_decay"],
            2,
        )
        self.assertEqual(later_reliance["scores"]["event"]["signed_score"], expected_signed)
        self.assertAlmostEqual(
            later_reliance["scores"]["event"]["signed_score"],
            round(
                reliance["scores"]["event"]["signed_score"]
                * later_reliance["scores"]["recency_decay"],
                2,
            ),
            delta=0.010001,  # The initial score was already rounded to cents.
        )

        # Querying at the current clock reproduces the same point-in-time view.
        clock.advance(minutes=5)
        current = service.research.events(as_of="2026-12-28T16:05:00+00:00")
        self.assertEqual(current["count"], 2)
        self.assertEqual(fetcher.calls, calls_before_research)

    def test_later_publication_correction_cannot_change_bounded_candidates(self):
        journal = NewsJournal(self.db_path)
        initial = make_payload("nw_initial")
        newer = make_payload(
            "nw_newer",
            first_observed_at="2026-12-28T15:15:00+00:00",
        )
        for payload in (initial, newer):
            journal.save_event(payload, [], observed_at=payload["first_observed_at"])
        cutoff = "2026-12-28T15:30:00+00:00"
        before = journal.research_events(as_of=cutoff, limit=1)
        self.assertEqual([event["event_id"] for event in before], ["nw_newer"])

        corrected = dict(initial, published_at="2026-12-28T17:00:00+00:00",
                         content_hash="corrected-hash")
        journal.save_event(corrected, [], observed_at="2026-12-28T17:00:00+00:00")
        after = journal.research_events(as_of=cutoff, limit=1)
        self.assertEqual([event["event_id"] for event in after], ["nw_newer"])

    def test_future_publication_and_stored_matches_are_respected(self):
        journal = NewsJournal(self.db_path)
        future_payload = make_payload(
            "nw_future",
            title="Reliance Industries shares jump 5% after strong Q3 results",
            url="https://example.com/future",
            content_hash="h-future",
            published_at="2026-12-28T17:00:00+00:00",
            first_observed_at="2026-12-28T16:00:00+00:00",
        )
        journal.save_event(
            future_payload, [make_match("RELIANCE")], observed_at="2026-12-28T16:00:00+00:00"
        )
        stored_match_payload = make_payload(
            "nw_stored",
            title="Reliance Industries announces new energy investment",
            url="https://example.com/stored",
            content_hash="h-stored",
            published_at="2026-12-28T15:50:00+00:00",
            first_observed_at="2026-12-28T15:55:00+00:00",
        )
        journal.save_event(
            stored_match_payload, [], observed_at="2026-12-28T15:55:00+00:00"
        )
        research = ResearchService(journal)

        before_publication = research.events(as_of="2026-12-28T16:30:00+00:00")
        self.assertEqual([event["event_id"] for event in before_publication["events"]], ["nw_stored"])
        self.assertEqual(before_publication["events"][0]["symbols"], [])
        self.assertEqual(before_publication["events"][0]["matches"], [])
        self.assertEqual(before_publication["counts_by_symbol"], {})

        complete = research.events(as_of="2026-12-28T17:00:00+00:00")
        self.assertEqual(
            {event["event_id"] for event in complete["events"]}, {"nw_future", "nw_stored"}
        )
        future = next(event for event in complete["events"] if event["event_id"] == "nw_future")
        self.assertEqual(future["published_at"], "2026-12-28T17:00:00+00:00")
        self.assertEqual(future["first_observed_at"], "2026-12-28T16:00:00+00:00")
        self.assertEqual(future["effective_time"], "2026-12-28T17:00:00+00:00")
        self.assertEqual(future["scores"]["age_hours"], 0.0)
        self.assertEqual(future["symbols"][0]["symbol"], "RELIANCE")
        # Stored matches are used even when the title mentions a known company.
        stored = next(event for event in complete["events"] if event["event_id"] == "nw_stored")
        self.assertEqual(stored["symbols"], [])
        self.assertEqual(complete["counts_by_symbol"], {"RELIANCE": 1})

        still_hidden = research.events(as_of="2026-12-28T16:59:59+00:00")
        self.assertEqual([event["event_id"] for event in still_hidden["events"]], ["nw_stored"])

    def test_corrections_reverted_and_duplicate_status_reevaluated(self):
        start = BASE_NOW
        original_reliance = make_item(
            external_id="et-a",
            url="https://et.example/a",
            title="Reliance Industries shares jump 5% after strong Q3 results",
            summary="Net profit rises 12% to Rs 5,000 crore; beats estimates.",
            published_at=start - timedelta(hours=1),
        )
        original_tcs = make_item(
            external_id="et-d",
            url="https://et.example/d",
            title="TCS wins large order from global bank",
            summary="Order worth Rs 1,200 crore.",
            published_at=start - timedelta(minutes=55),
        )
        fetcher = FakeFetcher({"et_markets": fetch_result([original_reliance, original_tcs])})
        service, _journal, clock = self.make_service(fetcher=fetcher, cooldown=0)
        service.refresh()
        feed = {event["title"]: event for event in service.feed()["events"]}
        reliance_id = feed["Reliance Industries shares jump 5% after strong Q3 results"]["event_id"]
        tcs_id = feed["TCS wins large order from global bank"]["event_id"]

        # At 17:00 the Reliance story is corrected to negative, and the TCS
        # story's headline is revised to match the corrected Reliance headline,
        # making it a duplicate from that point onward.
        clock.now = start + timedelta(hours=1)
        corrected_title = "Reliance Industries shares fall after weak Q3 results"
        fetcher.payloads["et_markets"] = fetch_result([
            make_item(
                external_id="et-a",
                url="https://et.example/a",
                title=corrected_title,
                summary="Net loss widens; misses estimates.",
                published_at=start - timedelta(hours=1),
            ),
            make_item(
                external_id="et-d",
                url="https://et.example/d",
                title=corrected_title,
                summary="Net loss widens; misses estimates.",
                published_at=start - timedelta(minutes=55),
            ),
        ])
        corrected_run = service.refresh()["run"]
        self.assertEqual(corrected_run["updated_count"], 2)
        self.assertEqual(corrected_run["inserted_count"], 0)
        current_feed = service.feed(include_duplicates=True)
        current_by_id = {event["event_id"]: event for event in current_feed["events"]}
        self.assertTrue(current_by_id[tcs_id]["is_duplicate"])
        self.assertEqual(current_by_id[tcs_id]["duplicate_of"], reliance_id)
        self.assertEqual(current_by_id[reliance_id]["sentiment"], "negative")
        self.assertFalse(current_by_id[reliance_id]["is_duplicate"])
        self.assertEqual(service.feed()["total"], 1)

        # Point-in-time view before the correction: both original stories are
        # visible, primary and reconstructed from before snapshots.
        before = service.research.events(as_of="2026-12-28T16:30:00+00:00")
        self.assertEqual(before["count"], 2)
        self.assertEqual(before["total_matching"], 2)
        before_by_id = {event["event_id"]: event for event in before["events"]}
        self.assertEqual(
            before_by_id[reliance_id]["title"],
            "Reliance Industries shares jump 5% after strong Q3 results",
        )
        self.assertEqual(before_by_id[reliance_id]["sentiment"], "positive")
        self.assertGreater(before_by_id[reliance_id]["scores"]["event"]["signed_score"], 0)
        self.assertEqual(before_by_id[reliance_id]["corrections_applied"], 1)
        self.assertFalse(before_by_id[reliance_id]["is_duplicate"])
        self.assertEqual(before_by_id[tcs_id]["title"], "TCS wins large order from global bank")
        self.assertEqual(before_by_id[tcs_id]["sentiment"], "positive")
        self.assertEqual(before_by_id[tcs_id]["symbols"][0]["symbol"], "TCS")
        self.assertFalse(before_by_id[tcs_id]["is_duplicate"])
        self.assertIsNone(before_by_id[tcs_id]["duplicate_of"])
        self.assertEqual(before_by_id[tcs_id]["corrections_applied"], 1)
        self.assertEqual(before["counts_by_symbol"], {"RELIANCE": 1, "TCS": 1})

        # A filter that matches only the post-correction title must not leak.
        before_reliance = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", symbol="TCS"
        )
        self.assertEqual([event["event_id"] for event in before_reliance["events"]], [tcs_id])
        before_category = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", category="regulatory_legal"
        )
        self.assertEqual(before_category["count"], 0)

        # Point-in-time view after the correction: corrected primary only, and
        # the duplicate becomes visible only with include_duplicates=True.
        after = service.research.events(as_of="2026-12-28T17:30:00+00:00")
        self.assertEqual(after["count"], 1)
        self.assertEqual(after["total_matching"], 1)
        self.assertEqual(after["events"][0]["event_id"], reliance_id)
        self.assertEqual(after["events"][0]["title"], corrected_title)
        self.assertEqual(after["events"][0]["sentiment"], "negative")
        self.assertLess(after["events"][0]["scores"]["event"]["signed_score"], 0)
        self.assertEqual(after["events"][0]["corrections_applied"], 0)
        self.assertEqual(after["counts_by_symbol"], {"RELIANCE": 1})

        after_all = service.research.events(
            as_of="2026-12-28T17:30:00+00:00", include_duplicates=True
        )
        self.assertEqual(after_all["count"], 2)
        after_by_id = {event["event_id"]: event for event in after_all["events"]}
        self.assertTrue(after_by_id[tcs_id]["is_duplicate"])
        self.assertEqual(after_by_id[tcs_id]["duplicate_of"], reliance_id)
        self.assertEqual(after_by_id[tcs_id]["corrections_applied"], 0)
        self.assertEqual(
            after_all["filters"]["include_duplicates"], True
        )

        # Symbol summary before the correction still reflects pre-correction
        # sentiment and matches.
        symbol_before = service.research.symbol_summary(
            "TCS", as_of="2026-12-28T16:30:00+00:00"
        )
        self.assertEqual(symbol_before["event_count"], 1)
        self.assertEqual(symbol_before["events"][0]["event_id"], tcs_id)
        self.assertGreater(symbol_before["net_signed_score"], 0)
        symbol_after = service.research.symbol_summary(
            "TCS", as_of="2026-12-28T17:30:00+00:00"
        )
        self.assertEqual(symbol_after["event_count"], 0)
        self.assertEqual(symbol_after["events"], [])

    def test_filters_validation_and_symbol_summary_point_in_time(self):
        service, _journal, clock = self.make_service(providers=(), cooldown=0)
        service.import_records({
            "authorized": True,
            "source_label": "Research fixture",
            "authorization_note": "Synthetic fixture for look-ahead tests.",
            "records": [
                {
                    "title": "Reliance Industries shares jump 5% after strong Q3 results",
                    "summary": "Net profit rises 12%.",
                    "url": "https://example.com/r1",
                    "published_at": "2026-12-28T14:00:00+00:00",
                    "external_id": "r1",
                },
                {
                    "title": "TCS wins large order from global bank",
                    "summary": "Order worth Rs 1,200 crore.",
                    "url": "https://example.com/t1",
                    "published_at": "2026-12-28T15:30:00+00:00",
                    "external_id": "t1",
                },
                {
                    "title": "SEBI imposes penalty on Reliance Industries for disclosure lapses",
                    "summary": "Regulator orders fine of Rs 2 crore.",
                    "url": "https://example.com/r2",
                    "published_at": "2026-12-28T15:45:00+00:00",
                    "external_id": "r2",
                },
            ],
        })
        clock.advance(hours=1)
        service.import_records({
            "authorized": True,
            "source_label": "Research fixture",
            "authorization_note": "Synthetic fixture for look-ahead tests.",
            "records": [
                {
                    "title": "Infosys shares fall after weak guidance",
                    "summary": "Brokerage cuts target price.",
                    "url": "https://example.com/i1",
                    "published_at": "2026-12-28T16:30:00+00:00",
                    "external_id": "i1",
                },
            ],
        })

        all_before = service.research.events(as_of="2026-12-28T16:30:00+00:00")
        self.assertEqual(all_before["total_matching"], 3)
        self.assertEqual(len(all_before["events"]), 3)
        self.assertEqual(
            all_before["counts_by_symbol"], {"RELIANCE": 2, "TCS": 1}
        )
        self.assertNotIn("INFY", all_before["counts_by_symbol"])

        reliance = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", symbol="reliance-eq"
        )
        self.assertEqual(reliance["count"], 2)
        self.assertEqual(reliance["filters"]["symbol"], "RELIANCE")
        self.assertEqual(reliance["counts_by_symbol"], {"RELIANCE": 2})
        self.assertEqual(
            {event["sentiment"] for event in reliance["events"]},
            {"positive", "negative"},
        )
        tcs = service.research.events(as_of="2026-12-28T16:30:00+00:00", symbol="TCS")
        self.assertEqual([event["primary_symbol"] for event in tcs["events"]], ["TCS"])
        earnings = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", category="earnings"
        )
        self.assertEqual(earnings["count"], 1)
        self.assertEqual(earnings["filters"]["category"], "earnings")
        self.assertEqual(earnings["events"][0]["category"], "earnings")
        regulatory = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", category="regulatory_legal"
        )
        self.assertEqual(regulatory["count"], 1)
        self.assertEqual(regulatory["events"][0]["primary_symbol"], "RELIANCE")

        # Horizon filtering uses effective visibility time relative to as_of.
        short = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", horizon_hours=0.25
        )
        self.assertEqual(short["count"], 0)
        self.assertEqual(short["total_matching"], 0)
        hour = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", horizon_hours=1
        )
        self.assertEqual(hour["count"], 3)
        newest = service.research.events(
            as_of="2026-12-28T17:30:00+00:00", horizon_hours=0.5
        )
        self.assertEqual(newest["count"], 1)
        self.assertEqual(newest["events"][0]["primary_symbol"], "INFY")
        self.assertEqual(newest["filters"]["horizon_hours"], 0.5)

        limited = service.research.events(
            as_of="2026-12-28T16:30:00+00:00", limit=1
        )
        self.assertEqual(limited["count"], 1)
        self.assertEqual(limited["total_matching"], 3)
        self.assertEqual(limited["filters"]["limit"], 1)
        self.assertEqual(limited["counts_by_symbol"], {"RELIANCE": 2, "TCS": 1})
        self.assertEqual(service.research.events(as_of="2026-12-28T16:30:00+00:00", limit=0)["filters"]["limit"], 1)
        self.assertEqual(service.research.events(as_of="2026-12-28T16:30:00+00:00", limit=9999)["filters"]["limit"], 500)

        for kwargs in (
            {"as_of": "2026-12-28T16:30:00"},
            {"as_of": "not-a-date"},
            {"as_of": "2026-12-28T16:30:00+00:00", "category": "unknown"},
            {"as_of": "2026-12-28T16:30:00+00:00", "horizon_hours": 0},
            {"as_of": "2026-12-28T16:30:00+00:00", "horizon_hours": -5},
            {"as_of": "2026-12-28T16:30:00+00:00", "horizon_hours": 8761},
            {"as_of": "2026-12-28T16:30:00+00:00", "symbol": "bad symbol!"},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    service.research.events(**kwargs)

        symbol_summary = service.research.symbol_summary(
            "RELIANCE-EQ", as_of="2026-12-28T16:30:00+00:00"
        )
        self.assertEqual(symbol_summary["symbol"], "RELIANCE")
        self.assertTrue(symbol_summary["known_symbol"])
        self.assertEqual(symbol_summary["as_of"], "2026-12-28T16:30:00+00:00")
        self.assertEqual(symbol_summary["event_count"], 2)
        self.assertEqual(symbol_summary["window_hours"], 72.0)
        self.assertTrue(symbol_summary["conflict_detected"])
        self.assertEqual(symbol_summary["conflict_penalty_factor"], 0.5)
        self.assertEqual(symbol_summary["positive_event_count"], 1)
        self.assertEqual(symbol_summary["negative_event_count"], 1)
        self.assertEqual(
            symbol_summary["net_signed_score"],
            round(symbol_summary["raw_signed_score_sum"] * 0.5, 2),
        )
        self.assertTrue(symbol_summary["duplicates_excluded"])
        self.assertTrue(symbol_summary["duplicate_events_excluded"])
        self.assertTrue(symbol_summary["look_ahead_safe"])
        self.assertTrue(symbol_summary["read_only"])
        self.assertFalse(symbol_summary["triggers_provider_requests"])
        self.assertTrue(symbol_summary["disclosures"])
        self.assertEqual(len(symbol_summary["events"]), 2)
        self.assertTrue(all(event["as_of"] == "2026-12-28T16:30:00+00:00" for event in symbol_summary["events"]))
        self.assertFalse(symbol_summary["calibrated_probability"])

        infy_later = service.research.symbol_summary(
            "infy", as_of="2026-12-28T17:30:00+00:00", window_hours=1.0
        )
        self.assertEqual(infy_later["symbol"], "INFY")
        self.assertEqual(infy_later["event_count"], 1)
        self.assertLess(infy_later["net_signed_score"], 0)
        self.assertEqual(infy_later["events"][0]["first_observed_at"], "2026-12-28T17:00:00+00:00")
        self.assertEqual(infy_later["events"][0]["effective_time"], "2026-12-28T17:00:00+00:00")

        unknown = service.research.symbol_summary(
            "NOTREAL", as_of="2026-12-28T16:30:00+00:00"
        )
        self.assertFalse(unknown["known_symbol"])
        self.assertEqual(unknown["event_count"], 0)
        self.assertEqual(unknown["events"], [])
        self.assertEqual(unknown["net_signed_score"], 0.0)

        # Window boundary excludes older events relative to as_of.
        narrow = service.research.symbol_summary(
            "RELIANCE", as_of="2026-12-28T16:30:00+00:00", window_hours=1.5
        )
        self.assertEqual(narrow["event_count"], 2)
        # At 16:30, start is 15:00; events at 16:00 remain. At 16:30 minus
        # 0.5h effectively excludes nothing observed at 16:00? Verify boundary
        # at 17:00 instead where 16:00 is 1h old.
        boundary = service.research.symbol_summary(
            "RELIANCE", as_of="2026-12-28T17:00:00+00:00", window_hours=1.0
        )
        self.assertEqual(boundary["event_count"], 2)
        older_window = service.research.symbol_summary(
            "RELIANCE", as_of="2026-12-28T17:30:00+00:00", window_hours=1.0
        )
        self.assertEqual(older_window["event_count"], 0)

        self.assertEqual(
            service.research.symbol_summary(
                "RELIANCE", as_of="2026-12-28T16:30:00+00:00", event_limit=1
            )["events"].__len__(),
            1,
        )
        self.assertEqual(
            service.research.symbol_summary(
                "RELIANCE", as_of="2026-12-28T16:30:00+00:00", event_limit=0
            )["events"].__len__(),
            1,
        )
        for kwargs in (
            {"as_of": "2026-12-28T16:30:00"},
            {"as_of": "bad"},
            {"as_of": "2026-12-28T16:30:00+00:00", "window_hours": 0.5},
            {"as_of": "2026-12-28T16:30:00+00:00", "window_hours": 721},
        ):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    service.research.symbol_summary("RELIANCE", **kwargs)
        with self.assertRaises(ValueError):
            service.research.symbol_summary("bad symbol!", as_of="2026-12-28T16:30:00+00:00")


if __name__ == "__main__":
    unittest.main()
