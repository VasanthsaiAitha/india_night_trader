"""Offline regressions for news evidence, grouping and receipt timing."""

from __future__ import annotations

import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

import httpx

from backend.news.classification import classify_event
from backend.news.config import NewsSettings
from backend.news.matching import match_symbols
from backend.news.providers import NewsHTTPFetcher
from backend.news.service import NewsService
from backend.persistence.news_journal import NewsJournal
from backend.persistence.news_schema import SCHEMA_VERSION
from tests.news_helpers import BASE_NOW, FakeFetcher, MutableClock, fetch_result, make_item


class NewsQualityTests(unittest.TestCase):
    def setUp(self):
        state = tempfile.TemporaryDirectory()
        self.addCleanup(state.cleanup)
        self.journal = NewsJournal(Path(state.name) / "news.sqlite3")

    def test_business_sentiment_is_distinct_from_price_risk_and_speculation(self):
        examples = (
            ("Orchid Bank shares end winning streak despite rebound", "neutral"),
            ("Orchid Pharma shares recover after early losses", "neutral"),
            ("Orchid Bank reports cyberattack; no impact on payments", "negative"),
            ("Orchid Bank denies fraud; CEO resigns", "negative"),
            ("Orchid Bank previously reported fraud", "neutral"),
            ("Orchid Bank may face a fraud investigation", "neutral"),
            ("Orchid Bank acquires minority stake", "neutral"),
            ("Orchid Bank announces buyback", "neutral"),
            ("Orchid Bank profit rises but results miss expectations", "mixed"),
            ("Orchid Bank profit falls but results beat estimates", "mixed"),
            ("Orchid Bank profit growth despite declining margins", "mixed"),
            ("Orchid Bank net loss narrows", "positive"),
            ("Orchid Bank wins contract", "positive"),
            ("Orchid Bank contract cancelled", "negative"),
        )
        for headline, expected in examples:
            with self.subTest(headline=headline):
                self.assertEqual(classify_event(headline)["sentiment"], expected)
        incident = classify_event("Orchid Bank reports data breach")["explanation"]
        self.assertEqual(incident["risks"][0]["kind"], "cybersecurity")
        price = classify_event("Orchid Bank shares rebound")["explanation"]
        self.assertEqual(price["price_movement"][0]["direction"], "recovery")
        self.assertTrue(classify_event("Orchid Bank may face a penalty")["explanation"]["uncertain"])

    def test_entity_relationships_and_ambiguity(self):
        def roles(headline, summary=""):
            return {
                match["symbol"]: match["explanation"]["relationship"]
                for match in match_symbols(headline, summary)["matches"]
            }

        self.assertEqual(roles("Vedanta Aluminium expands capacity"), {})
        self.assertEqual(roles("Reliance shares rise"), {"RELIANCE": "primary_subject"})
        self.assertEqual(roles("Reliance Power signs contract"), {})
        self.assertEqual(roles("Reliance Retail expands"), {"RELIANCE": "parent_company"})
        self.assertEqual(roles("L&T digital arm launches platform"), {"LT": "parent_company"})
        self.assertEqual(roles("Orchid receives a loan from ICICI Bank"), {"ICICIBANK": "counterparty"})
        self.assertEqual(
            roles("Infosys and TCS publish quarterly results"),
            {"INFY": "primary_subject", "TCS": "secondary_subject"},
        )
        self.assertEqual(roles("Idea gains momentum; yes, itc and lt appear in the notes"), {})
        self.assertEqual(roles("TCS wins contract", "Disclosure: Reliance Industries owns the publisher."),
                         {"TCS": "primary_subject"})

    def test_receipt_boundary_and_cooldown_use_the_completed_response(self):
        clock = MutableClock()
        body = b"""<rss><channel><item><title>Infosys reports profit growth</title>
        <link>https://example.com/infosys</link></item></channel></rss>"""

        def respond(_request):
            clock.advance(seconds=10)
            return httpx.Response(200, content=body)

        service = NewsService(
            self.journal,
            NewsSettings(enabled_provider_ids=("et_markets",)),
            fetcher=NewsHTTPFetcher(transport=httpx.MockTransport(respond), now_fn=clock),
            now_fn=clock,
        )
        run = service.refresh()["run"]
        self.assertEqual(run["started_at"], BASE_NOW.isoformat())
        self.assertEqual(run["providers"][0]["received_at"], clock.now.isoformat())
        self.assertEqual(service.research.events(as_of=(clock.now - timedelta(seconds=1)).isoformat())["count"], 0)
        event = service.research.events(as_of=clock.now.isoformat())["events"][0]
        self.assertEqual(event["first_observed_at"], clock.now.isoformat())
        self.assertEqual(event["published_at"], clock.now.isoformat())
        self.assertTrue(event["published_at_inferred"])
        self.assertGreater(service.status()["providers"][0]["next_allowed_at"], clock.now.isoformat())

    def test_contract_group_keeps_sources_and_excludes_independent_and_evolving_events(self):
        clock = MutableClock()
        initial = make_item(
            external_id="et-award", title="Infosys wins Rs 200 crore contract for radar calibration",
            summary="Radar calibration for national observatories.", published_at=BASE_NOW - timedelta(minutes=20),
        )

        def mint(key, title):
            return make_item(
                provider_id="mint_markets", source_name="Mint", external_id=key,
                url=f"https://example.com/{key}", title=title, summary="",
                published_at=BASE_NOW - timedelta(minutes=10),
            )

        wire = mint("same", "Infosys receives radar calibration contract worth Rs 200 crore")
        different = mint("other", "Infosys receives radar calibration contract worth Rs 300 crore")
        fetcher = FakeFetcher({"et_markets": fetch_result([initial]), "mint_markets": fetch_result([wire, different])})
        service = NewsService(
            self.journal, NewsSettings(enabled_provider_ids=("et_markets", "mint_markets"), refresh_cooldown_seconds=0),
            fetcher=fetcher, now_fn=clock,
        )
        self.assertEqual(service.refresh()["run"]["duplicate_count"], 1)
        rows = service.feed(include_duplicates=True)["events"]
        member = next(row for row in rows if row["is_duplicate"])
        self.assertEqual(member["title"], wire.title)
        self.assertEqual(member["duplicate_reason"], "same_contract_announcement")
        self.assertEqual(service.feed()["total"], 2)
        self.assertEqual(service.research.events(as_of=BASE_NOW.isoformat())["count"], 2)
        self.assertEqual(service.event_detail(member["event_id"])["duplicates"][0]["title"], initial.title)
        self.assertEqual(service.event_detail(member["duplicate_of"])["duplicates"][0]["title"], wire.title)

        clock.advance(hours=1)
        cancellation = mint("same", "Infosys cancels radar calibration contract worth Rs 200 crore")
        fetcher.payloads["mint_markets"] = fetch_result([cancellation])
        service.refresh()
        detail = service.event_detail(member["event_id"])
        self.assertEqual(detail["correction_count"], 1)
        self.assertFalse(detail["event"]["is_duplicate"])
        self.assertEqual(detail["event"]["sentiment"], "negative")
        self.assertEqual(service.research.events(as_of=BASE_NOW.isoformat())["count"], 2)
        self.assertEqual(service.research.events(as_of=clock.now.isoformat())["count"], 3)

    def test_existing_schema_and_audit_bound_remain_readable(self):
        clock = MutableClock()
        service = NewsService(
            self.journal, NewsSettings(enabled_provider_ids=("et_markets",)),
            fetcher=FakeFetcher({"et_markets": fetch_result([make_item()])}), now_fn=clock,
        )
        service.refresh()
        # Simulate the existing schema's legacy refresh using an explicit run completion.
        with self.journal.connect() as db:
            db.execute("UPDATE news_ingest_runs SET finished_at = ?", ((BASE_NOW + timedelta(seconds=10)).isoformat(),))
        reopened = NewsJournal(self.journal.path)
        self.assertEqual(reopened.schema_version(), SCHEMA_VERSION)
        self.assertEqual(service.research.events(as_of=BASE_NOW.isoformat())["count"], 0)
        self.assertEqual(service.research.events(as_of=(BASE_NOW + timedelta(seconds=10)).isoformat())["count"], 1)
