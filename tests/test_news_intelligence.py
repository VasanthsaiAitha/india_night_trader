"""Offline tests for deterministic classification, heuristic scoring and optional AI."""

from __future__ import annotations

import copy
import json
import math
import unittest
from datetime import datetime, timedelta, timezone

import httpx

from backend.news.ai import (
    AI_DISABLED_NOTE,
    AI_PROVIDER_NAME,
    LocalHTTPAnalyzer,
    NullAnalyzer,
    build_ai_payload,
    validate_ai_assessment,
    validate_loopback_url,
)
from backend.news.classification import CATEGORIES, classify_event
from backend.news.scoring import (
    DISCLAIMER,
    aggregate_events_for_symbol,
    aggregate_market,
    compute_scores,
    event_effective_time,
    event_visible_at,
    recency_decay,
)

UTC = timezone.utc
EVENT_TIME = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
OBSERVED_TIME = datetime(2026, 12, 28, 11, 0, tzinfo=UTC)


def make_event(
    event_id: str = "nw_1",
    *,
    published_at: str = "2026-12-28T10:00:00+00:00",
    first_observed_at: str = "2026-12-28T11:00:00+00:00",
    sentiment: str = "positive",
    sentiment_score: float = 0.5,
    materiality: float = 0.8,
    relevance: float = 0.9,
    heuristic_confidence: float = 0.8,
    category: str = "earnings",
    is_duplicate: bool = False,
    matches: list[dict] | None = None,
    title: str | None = None,
) -> dict:
    return {
        "event_id": event_id,
        "title": title or f"Headline for {event_id}",
        "published_at": published_at,
        "first_observed_at": first_observed_at,
        "sentiment": sentiment,
        "sentiment_score": sentiment_score,
        "materiality": materiality,
        "relevance": relevance,
        "heuristic_confidence": heuristic_confidence,
        "category": category,
        "is_duplicate": is_duplicate,
        "scope": "company" if matches else "market",
        "matches": matches or [],
        "source_name": "Economic Times",
    }


def match(symbol: str = "RELIANCE", confidence: float = 0.92) -> dict:
    return {
        "symbol": symbol,
        "confidence": confidence,
        "match_type": "company_phrase",
        "matched_text": "Reliance Industries",
        "review_required": False,
    }


class ClassificationTests(unittest.TestCase):
    def test_earnings_classification_is_explainable_and_not_a_probability(self):
        result = classify_event(
            "Reliance Industries shares jump 5% after strong Q3 results",
            "Net profit rises 12% to Rs 5,000 crore; company beats estimates.",
            has_symbol_match=True,
        )
        self.assertEqual(result["category"], "earnings")
        self.assertEqual(result["sentiment"], "positive")
        self.assertGreater(result["sentiment_score"], 0.5)
        self.assertLessEqual(result["sentiment_score"], 1.0)
        self.assertEqual(result["scope"], "company")
        self.assertFalse(result["calibrated_probability"])
        self.assertIn("not investment advice", result["explanation"]["disclaimer"].lower())
        self.assertIn("not a validated", result["explanation"]["confidence"]["note"].lower())
        explanation = result["explanation"]
        self.assertEqual(explanation["ruleset"], "news-rules-v2")
        self.assertEqual(explanation["category"]["selected"], "earnings")
        self.assertTrue(explanation["category"]["scores"]["earnings"] > 0)
        self.assertTrue(explanation["category"]["hits"])
        self.assertTrue(all(
            {"term", "weight", "source", "matched_text"} <= set(hit)
            for hit in explanation["category"]["hits"]
        ))
        sentiment = explanation["sentiment"]
        self.assertGreater(sentiment["positive_weight"], sentiment["negative_weight"])
        self.assertEqual(sentiment["negative_weight"], 0.0)
        self.assertGreaterEqual(len(sentiment["hits"]), 2)
        self.assertIn("formula", sentiment)
        self.assertIn("negation_rule", sentiment)
        materiality = explanation["materiality"]
        self.assertAlmostEqual(materiality["final"], result["materiality"], places=4)
        self.assertTrue(materiality["keyword_hits"])
        self.assertTrue(materiality["category_base"] <= result["materiality"] <= 1.0)
        confidence = explanation["confidence"]
        self.assertAlmostEqual(
            confidence["combined"],
            0.5 * confidence["category_component"] + 0.5 * confidence["sentiment_component"],
            places=4,
        )
        self.assertEqual(confidence["combined"], result["heuristic_confidence"])
        self.assertEqual(explanation["scope"]["selected"], "company")
        self.assertTrue(explanation["scope"]["has_symbol_match"])

    def test_negative_events_and_negation_neutralization(self):
        negative = classify_event(
            "Reliance Industries shares fall after weak Q3 results",
            "Net loss widens; company misses estimates.",
            has_symbol_match=True,
        )
        self.assertEqual(negative["category"], "earnings")
        self.assertEqual(negative["sentiment"], "negative")
        self.assertLess(negative["sentiment_score"], -0.3)

        negated = classify_event(
            "Company does not report profit rise",
            "No positive growth was reported.",
        )
        self.assertEqual(negated["sentiment"], "neutral")
        self.assertEqual(negated["sentiment_score"], 0.0)
        # Negated terms are recorded with their polarity but contribute no weight.
        self.assertEqual(negated["explanation"]["sentiment"]["positive_weight"], 0.0)
        self.assertEqual(negated["explanation"]["sentiment"]["negative_weight"], 0.0)
        negated_hits = [
            hit for hit in negated["explanation"]["sentiment"]["hits"] if hit["negated"]
        ]
        self.assertTrue(negated_hits)
        self.assertEqual({hit["polarity"] for hit in negated_hits}, {"positive"})
        neutral = classify_event("Acme Corp announces new factory", "No known keywords.")
        self.assertEqual(neutral["sentiment"], "neutral")
        self.assertEqual(neutral["sentiment_score"], 0.0)
        self.assertEqual(neutral["scope"], "market")

    def test_mixed_sentiment_detected(self):
        mixed = classify_event(
            "Company beats estimates and misses estimates",
            "Shares rise and fall after results.",
            has_symbol_match=True,
        )
        self.assertEqual(mixed["sentiment"], "mixed")
        self.assertAlmostEqual(
            mixed["explanation"]["confidence"]["sentiment_component"], 0.50, places=4
        )

    def test_category_taxonomy_cases(self):
        cases = [
            ("Reliance Q3 results beat estimates", "Net profit rises.", "earnings"),
            ("SEBI imposes penalty on company for disclosure lapses", "Regulator orders fine.", "regulatory_legal"),
            ("Company wins large order from Indian Railways", "Contract worth Rs 1,200 crore.", "orders_contracts"),
            ("Board approves dividend and buyback of shares", "Capital return announced.", "capital_action"),
            ("Company acquires 51% stake in rival", "Acquisition expands presence.", "mna_stake"),
            ("CEO resigns from company; board appoints new MD", "Management change.", "management_board"),
            ("Brokerage upgrades stock to buy with higher target", "Analyst positive.", "analyst_rating"),
            ("Company launches new product in India", "Operations expand.", "product_operations"),
            ("RBI holds repo rate; Bank Nifty rallies", "Monetary policy decision.", "macro_policy"),
            ("Sensex closes higher as Nifty rallies", "Market commentary.", "market_commentary"),
            ("Acme Corp announces new factory", "No known keywords.", "product_operations"),
        ]
        self.assertEqual(len(CATEGORIES), 11)
        for title, summary, expected in cases:
            with self.subTest(title=title):
                self.assertEqual(classify_event(title, summary)["category"], expected)
        generic = classify_event("Company publishes annual report", "Routine filing.")
        self.assertEqual(generic["category"], "general")
        self.assertEqual(generic["explanation"]["confidence"]["category_component"], 0.30)

    def test_sector_scope_and_materiality_bounds(self):
        macro = classify_event(
            "RBI holds repo rate; Bank Nifty rallies as banking stocks gain",
            "Monetary policy keeps rates unchanged.",
        )
        self.assertEqual(macro["category"], "macro_policy")
        self.assertEqual(macro["scope"], "sector")
        self.assertIn("banking", macro["sectors"])
        self.assertTrue(macro["explanation"]["scope"]["sector_hits"])
        self.assertGreaterEqual(macro["materiality"], 0.02)
        self.assertLessEqual(macro["materiality"], 1.0)
        orders = classify_event("Company wins large order worth Rs 1200 crore", "5% growth")
        self.assertGreaterEqual(orders["materiality"], 0.02)
        self.assertLessEqual(orders["materiality"], 1.0)


class ScoringTests(unittest.TestCase):
    def test_effective_time_visibility_and_recency_decay(self):
        event = make_event()
        self.assertEqual(event_effective_time(event), OBSERVED_TIME)
        published_later = make_event(
            published_at="2026-12-28T12:00:00+00:00",
            first_observed_at="2026-12-28T11:00:00+00:00",
        )
        self.assertEqual(event_effective_time(published_later), datetime(2026, 12, 28, 12, 0, tzinfo=UTC))
        self.assertTrue(event_visible_at(event, OBSERVED_TIME))
        self.assertFalse(event_visible_at(event, OBSERVED_TIME - timedelta(seconds=1)))
        decay, age = recency_decay(
            as_of=OBSERVED_TIME + timedelta(hours=24),
            effective_time=OBSERVED_TIME,
        )
        self.assertEqual(decay, 0.5)
        self.assertEqual(age, 24.0)
        future_decay, future_age = recency_decay(
            as_of=OBSERVED_TIME - timedelta(hours=1),
            effective_time=OBSERVED_TIME,
        )
        self.assertEqual(future_decay, 0.0)
        self.assertEqual(future_age, -1.0)

    def test_compute_scores_event_and_symbol_formula(self):
        event = make_event(materiality=0.8, sentiment_score=0.5, relevance=0.5)
        as_of = OBSERVED_TIME + timedelta(hours=12)
        scores = compute_scores(event, as_of=as_of)
        expected_decay = round(0.5 ** 0.5, 6)
        self.assertAlmostEqual(scores["recency_decay"], expected_decay, places=6)
        self.assertEqual(scores["age_hours"], 12.0)
        expected_signed = round(100 * 0.5 * 0.8 * 0.5 * expected_decay, 2)
        self.assertEqual(scores["event"]["signed_score"], expected_signed)
        self.assertEqual(scores["event"]["impact_score"], abs(expected_signed))
        self.assertEqual(scores["method"], "deterministic_heuristic_v1")
        self.assertFalse(scores["calibrated_probability"])
        self.assertTrue(scores["heuristic_only"])
        self.assertTrue(scores["visible_at_as_of"])
        self.assertEqual(scores["event"]["visibility"], "visible")
        self.assertEqual(scores["disclaimer"], DISCLAIMER)
        self.assertIn("sentiment_score", scores["formula"]["event_signed_score"])
        self.assertEqual(scores["half_life_hours"], 24.0)

        matched_event = make_event(heuristic_confidence=0.8)
        matched_event.pop("relevance")  # Fall back to maximum match confidence.
        with_symbol = compute_scores(
            matched_event,
            as_of=OBSERVED_TIME,
            matches=[match("RELIANCE", 0.92), match("TCS", 0.6)],
        )
        self.assertEqual(with_symbol["symbols"][0]["symbol"], "RELIANCE")
        first = with_symbol["symbols"][0]
        self.assertEqual(first["signed_score"], round(100 * 0.5 * 0.8 * 0.92, 2))
        self.assertEqual(first["impact_score"], first["signed_score"])
        self.assertAlmostEqual(first["heuristic_confidence"], 0.8 * 0.92, places=4)
        self.assertEqual(first["components"]["classification_confidence"], 0.8)
        self.assertEqual(with_symbol["event"]["relevance"], 0.92)
        self.assertEqual(with_symbol["symbols"][1]["symbol"], "TCS")
        # Conflicting score field is never set by event-level scoring.
        self.assertFalse(with_symbol["event"]["conflict"])

    def test_compute_scores_before_visibility_is_zero_decay(self):
        event = make_event()
        scores = compute_scores(event, as_of=EVENT_TIME + timedelta(minutes=30))
        self.assertFalse(scores["visible_at_as_of"])
        self.assertEqual(scores["recency_decay"], 0.0)
        self.assertEqual(scores["event"]["visibility"], "not_yet_visible")
        self.assertEqual(scores["event"]["signed_score"], 0.0)

    def test_symbol_aggregation_conflict_dampening_windows_and_duplicates(self):
        positive = make_event(
            "nw_pos",
            sentiment="positive",
            sentiment_score=0.6,
            materiality=0.8,
            matches=[match()],
            published_at="2026-12-28T10:00:00+00:00",
            first_observed_at="2026-12-28T10:05:00+00:00",
        )
        negative = make_event(
            "nw_neg",
            sentiment="negative",
            sentiment_score=-0.5,
            materiality=0.7,
            category="regulatory_legal",
            matches=[match()],
            published_at="2026-12-28T11:00:00+00:00",
            first_observed_at="2026-12-28T11:05:00+00:00",
        )
        duplicate = make_event(
            "nw_dup",
            is_duplicate=True,
            sentiment="positive",
            sentiment_score=0.9,
            materiality=1.0,
            matches=[match()],
            published_at="2026-12-28T10:30:00+00:00",
            first_observed_at="2026-12-28T10:31:00+00:00",
        )
        old = make_event(
            "nw_old",
            sentiment="positive",
            sentiment_score=0.9,
            matches=[match()],
            published_at="2026-12-25T01:00:00+00:00",
            first_observed_at="2026-12-25T01:05:00+00:00",
        )
        future_observed = make_event(
            "nw_future",
            sentiment="positive",
            sentiment_score=0.9,
            matches=[match()],
            published_at="2026-12-28T11:30:00+00:00",
            first_observed_at="2026-12-28T13:00:00+00:00",
        )
        weak = make_event(
            "nw_weak",
            sentiment="positive",
            sentiment_score=0.1,
            materiality=0.1,
            matches=[match()],
            published_at="2026-12-28T12:00:00+00:00",
            first_observed_at="2026-12-28T12:01:00+00:00",
        )
        other_symbol = make_event(
            "nw_other",
            sentiment="positive",
            sentiment_score=0.8,
            materiality=0.9,
            matches=[match("TCS", 0.86)],
            published_at="2026-12-28T12:00:00+00:00",
            first_observed_at="2026-12-28T12:01:00+00:00",
        )
        as_of = datetime(2026, 12, 28, 12, 30, tzinfo=UTC)
        aggregate = aggregate_events_for_symbol(
            [positive, negative, duplicate, old, future_observed, weak, other_symbol],
            "RELIANCE",
            as_of=as_of,
        )
        self.assertEqual(
            {item["event_id"] for item in aggregate["contributions"]},
            {"nw_pos", "nw_neg", "nw_weak"},
        )
        self.assertTrue(aggregate["conflict_detected"])
        self.assertEqual(aggregate["conflict_penalty_factor"], 0.5)
        self.assertEqual(aggregate["positive_event_count"], 2)
        self.assertEqual(aggregate["negative_event_count"], 1)
        self.assertEqual(aggregate["conflicting_event_ids"], ["nw_neg", "nw_pos"])
        self.assertIn("nw_pos", aggregate["positive_strong_event_ids"])
        self.assertIn("nw_neg", aggregate["negative_strong_event_ids"])
        self.assertEqual(
            aggregate["net_signed_score"],
            round(aggregate["raw_signed_score_sum"] * 0.5, 2),
        )
        self.assertEqual(
            aggregate["gross_impact_score"],
            round(sum(item["impact_score"] for item in aggregate["contributions"]), 2),
        )
        self.assertEqual(aggregate["categories"], {"earnings": 2, "regulatory_legal": 1})
        self.assertTrue(aggregate["duplicate_events_excluded"])
        self.assertFalse(aggregate["calibrated_probability"])
        self.assertTrue(aggregate["heuristic_only"])
        self.assertEqual(aggregate["symbol"], "RELIANCE")
        self.assertEqual(aggregate["disclaimer"], DISCLAIMER)
        # The weak event is not strong polarity, so positive-only aggregation has no conflict.
        positive_only = aggregate_events_for_symbol([positive, weak], "RELIANCE", as_of=as_of)
        self.assertFalse(positive_only["conflict_detected"])
        self.assertEqual(positive_only["conflict_penalty_factor"], 1.0)
        self.assertEqual(positive_only["positive_strong_event_ids"], ["nw_pos"])
        # Unknown symbol produces an empty aggregate.
        empty = aggregate_events_for_symbol([positive], "UNKNOWN", as_of=as_of)
        self.assertEqual(empty["event_count"], 0)
        self.assertEqual(empty["net_signed_score"], 0.0)
        self.assertFalse(empty["conflict_detected"])
        # Window excludes older events when configured.
        short_window = aggregate_events_for_symbol(
            [positive, negative], "RELIANCE", as_of=as_of, window_hours=1.5
        )
        self.assertEqual(short_window["event_count"], 1)

    def test_market_aggregation_conflict_and_primary_only(self):
        positive = make_event(
            "nw_pos",
            sentiment="positive",
            sentiment_score=0.6,
            materiality=0.8,
            relevance=0.9,
            matches=[match()],
        )
        negative = make_event(
            "nw_neg",
            sentiment="negative",
            sentiment_score=-0.6,
            materiality=0.8,
            relevance=0.9,
            category="regulatory_legal",
            matches=[match("TCS")],
        )
        duplicate = make_event(
            "nw_dup",
            is_duplicate=True,
            sentiment="positive",
            sentiment_score=0.9,
            matches=[match()],
        )
        as_of = datetime(2026, 12, 28, 11, 30, tzinfo=UTC)
        market = aggregate_market([positive, negative, duplicate], as_of=as_of)
        self.assertEqual(market["event_count"], 2)
        self.assertTrue(market["primary_only"])
        self.assertEqual(market["by_category"], {"earnings": 1, "regulatory_legal": 1})
        self.assertEqual(market["by_sentiment"], {"negative": 1, "positive": 1})
        self.assertTrue(market["conflict_detected"])
        self.assertEqual(market["conflict_penalty_factor"], 0.5)
        self.assertEqual(
            market["net_signed_score"],
            round(market["raw_signed_score_sum"] * 0.5, 2),
        )
        self.assertEqual(market["category_signed_scores"]["earnings"], positive_signed := round(
            100 * 0.6 * 0.8 * 0.9 * (0.5 ** (0.5 / 24)), 2
        ))
        self.assertTrue(math.isfinite(positive_signed))
        self.assertFalse(market["calibrated_probability"])
        empty = aggregate_market([], as_of=as_of)
        self.assertEqual(empty["event_count"], 0)
        self.assertFalse(empty["conflict_detected"])


class OptionalAITests(unittest.TestCase):
    def test_null_analyzer_is_disabled_default(self):
        analyzer = NullAnalyzer()
        self.assertFalse(analyzer.enabled)
        status = analyzer.status()
        self.assertFalse(status["enabled"])
        self.assertEqual(status["provider"], "null")
        self.assertFalse(status["applied_to_scores"])
        self.assertTrue(status["deterministic_fallback"])
        self.assertEqual(status["note"], AI_DISABLED_NOTE)
        result = analyzer.analyze({"title": "x"}, {"category": "general"})
        self.assertFalse(result["enabled"])
        self.assertFalse(result["attempted"])
        self.assertFalse(result["accepted"])
        self.assertFalse(result["applied_to_scores"])
        self.assertEqual(result["fallback"], "deterministic_heuristics")

    def test_loopback_url_validation(self):
        self.assertEqual(
            validate_loopback_url("http://127.0.0.1:11434/api/generate"),
            "http://127.0.0.1:11434/api/generate",
        )
        self.assertEqual(
            validate_loopback_url("http://localhost:8080/api/generate"),
            "http://localhost:8080/api/generate",
        )
        self.assertEqual(
            validate_loopback_url("http://[::1]:11434/api/generate"),
            "http://[::1]:11434/api/generate",
        )
        for bad in (
            "http://example.com/api/generate",
            "https://api.openai.com/v1/chat",
            "http://127.0.0.1.evil.example/api/generate",
            "http://user:pass@127.0.0.1/api/generate",
            "ftp://127.0.0.1/api/generate",
            "http://127.0.0.1:11434",
            "http://127.0.0.1:11434/",
            "",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    validate_loopback_url(bad)

    def test_build_ai_payload_is_sanitized_text_only_without_secrets(self):
        article = {
            "title": "<b>Reliance</b> shares rise<script>alert(1)</script>",
            "summary": "<p>Net profit rises.</p>",
            "source_name": "Economic Times",
            "published_at": "2026-12-28T10:00:00+00:00",
            "broker_token": "SECRET-TOKEN",
            "NIGHT_TRADER_PASSWORD": "SECRET-PASSWORD",
        }
        deterministic = {"category": "earnings", "sentiment_score": 0.8}
        payload = build_ai_payload(article, deterministic)
        self.assertEqual(set(payload), {"model", "prompt", "stream", "format", "options"})
        self.assertEqual(payload["format"], "json")
        self.assertFalse(payload["stream"])
        self.assertEqual(payload["options"]["temperature"], 0)
        prompt = payload["prompt"]
        self.assertIn("UNTRUSTED EXTERNAL DATA", prompt)
        self.assertIn("Reliance shares rise", prompt)
        self.assertIn("Net profit rises.", prompt)
        self.assertNotIn("alert(1)", prompt)
        self.assertNotIn("SECRET-TOKEN", prompt)
        self.assertNotIn("SECRET-PASSWORD", prompt)
        self.assertNotIn("broker_token", prompt)
        self.assertNotIn("0.8", prompt)
        self.assertNotIn("SECRET", json.dumps(payload))

    def test_validate_ai_assessment_strict_schema(self):
        valid = validate_ai_assessment(
            '{"category": "earnings", "sentiment": "positive", "materiality": 0.75, "rationale": "  Q3 results beat estimates.  "}'
        )
        self.assertEqual(valid, {
            "category": "earnings",
            "sentiment": "positive",
            "materiality": 0.75,
            "rationale": "Q3 results beat estimates.",
        })
        valid_dict = validate_ai_assessment({
            "category": "general",
            "sentiment": "neutral",
            "materiality": 0,
            "rationale": "<p>Plain <b>text</b></p>",
        })
        self.assertEqual(valid_dict["materiality"], 0.0)
        self.assertEqual(valid_dict["rationale"], "Plain text")
        invalid_inputs = [
            "",
            "not json",
            "[]",
            {"category": "earnings"},
            {"category": "earnings", "sentiment": "positive", "materiality": 0.5, "rationale": "ok", "extra": 1},
            {"category": "unknown", "sentiment": "positive", "materiality": 0.5, "rationale": "ok"},
            {"category": "earnings", "sentiment": "bullish", "materiality": 0.5, "rationale": "ok"},
            {"category": "earnings", "sentiment": "positive", "materiality": True, "rationale": "ok"},
            {"category": "earnings", "sentiment": "positive", "materiality": "0.5", "rationale": "ok"},
            {"category": "earnings", "sentiment": "positive", "materiality": -0.1, "rationale": "ok"},
            {"category": "earnings", "sentiment": "positive", "materiality": 1.1, "rationale": "ok"},
            {"category": "earnings", "sentiment": "positive", "materiality": float("nan"), "rationale": "ok"},
            {"category": "earnings", "sentiment": "positive", "materiality": 0.5, "rationale": "   "},
            {"category": "earnings", "sentiment": "positive", "materiality": 0.5, "rationale": 5},
            None,
            123,
        ]
        for bad in invalid_inputs:
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    validate_ai_assessment(bad)

    def test_local_analyzer_valid_response_does_not_override_deterministic_fields(self):
        received = []

        def handler(request: httpx.Request) -> httpx.Response:
            received.append({
                "url": str(request.url),
                "body": json.loads(request.content.decode("utf-8")),
            })
            return httpx.Response(
                200,
                json={
                    "response": json.dumps({
                        "category": "earnings",
                        "sentiment": "positive",
                        "materiality": 0.88,
                        "rationale": "Q3 profit beat estimates.",
                    })
                },
            )

        analyzer = LocalHTTPAnalyzer(
            url="http://127.0.0.1:11434/api/generate",
            model="local-model",
            transport=httpx.MockTransport(handler),
        )
        self.assertTrue(analyzer.enabled)
        self.assertEqual(analyzer.provider, AI_PROVIDER_NAME)
        status = analyzer.status()
        self.assertTrue(status["loopback_only"])
        self.assertFalse(status["live_verified"])
        self.assertFalse(status["applied_to_scores"])
        self.assertEqual(status["endpoint_host"], "127.0.0.1")
        article = {"title": "Reliance Q3 results", "summary": "Net profit rises.", "source_name": "ET"}
        deterministic = {"category": "general", "sentiment": "neutral", "materiality": 0.2}
        before = copy.deepcopy(deterministic)
        result = analyzer.analyze(article, deterministic)
        self.assertEqual(deterministic, before)
        self.assertTrue(result["enabled"])
        self.assertTrue(result["attempted"])
        self.assertTrue(result["accepted"])
        self.assertFalse(result["applied_to_scores"])
        self.assertTrue(result["deterministic_fields_unchanged"])
        self.assertEqual(result["fallback"], "deterministic_heuristics")
        self.assertEqual(result["assessment"]["category"], "earnings")
        self.assertEqual(result["assessment"]["materiality"], 0.88)
        self.assertIsNone(result["error"])
        self.assertEqual(len(received), 1)
        self.assertEqual(received[0]["url"], "http://127.0.0.1:11434/api/generate")
        self.assertEqual(received[0]["body"]["model"], "local-model")
        self.assertIn("Reliance Q3 results", received[0]["body"]["prompt"])
        self.assertNotIn("broker", received[0]["body"])

    def test_local_analyzer_rejects_invalid_model_output_and_falls_back(self):
        responses = [
            httpx.Response(200, json={"response": "not json"}),
            httpx.Response(
                200,
                json={"response": json.dumps({
                    "category": "earnings",
                    "sentiment": "positive",
                    "materiality": 0.5,
                    "rationale": "ok",
                    "extra": "nope",
                })},
            ),
            httpx.Response(200, json={"response": json.dumps({
                "category": "earnings",
                "sentiment": "positive",
                "materiality": 2.0,
                "rationale": "ok",
            })}),
            httpx.Response(200, json={"unexpected": True}),
            httpx.Response(200, content=b"not-json"),
            httpx.Response(200, content=b"x" * 2000),
            httpx.Response(500, json={"error": "boom"}),
        ]
        for response in responses:
            with self.subTest(status=response.status_code, content=response.content[:20]):
                analyzer = LocalHTTPAnalyzer(
                    url="http://127.0.0.1:11434/api/generate",
                    model="local-model",
                    max_response_bytes=1024,
                    transport=httpx.MockTransport(lambda request, resp=response: resp),
                )
                result = analyzer.analyze({"title": "Headline"}, {"category": "general"})
                self.assertTrue(result["enabled"])
                self.assertTrue(result["attempted"])
                self.assertFalse(result["accepted"])
                self.assertFalse(result["applied_to_scores"])
                self.assertIsNone(result["assessment"])
                self.assertTrue(result["error"])
                self.assertEqual(result["fallback"], "deterministic_heuristics")

    def test_local_analyzer_handles_timeout_network_and_constructor_errors(self):
        def timeout(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("slow", request=request)

        analyzer = LocalHTTPAnalyzer(
            url="http://localhost:11434/api/generate",
            model="local-model",
            transport=httpx.MockTransport(timeout),
        )
        timeout_result = analyzer.analyze({"title": "Headline"}, {"category": "general"})
        self.assertEqual(timeout_result["error"], "timeout")
        self.assertFalse(timeout_result["accepted"])

        def network(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("offline", request=request)

        network_analyzer = LocalHTTPAnalyzer(
            url="http://localhost:11434/api/generate",
            model="local-model",
            transport=httpx.MockTransport(network),
        )
        network_result = network_analyzer.analyze({"title": "Headline"}, {"category": "general"})
        self.assertEqual(network_result["error"], "network_error")

        with self.assertRaises(ValueError):
            LocalHTTPAnalyzer(url="http://example.com/api/generate", model="local-model")
        with self.assertRaises(ValueError):
            LocalHTTPAnalyzer(url="http://127.0.0.1:11434/api/generate", model="   ")


if __name__ == "__main__":
    unittest.main()
