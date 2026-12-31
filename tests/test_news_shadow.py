from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import patch

from backend.news.shadow import classify_context, evaluate

AT = datetime(2026, 12, 30, 4, 0, tzinfo=timezone.utc)


def event(sentiment, *, key="article", age=1, symbol="INFY-EQ", observed=AT, **kwargs):
    return dict(event_id=key, sentiment=sentiment, materiality=.9,
                published_at=(AT-timedelta(hours=age)).isoformat(),
                first_observed_at=observed.isoformat(), matches=[{"symbol": symbol}], **kwargs)


class ShadowTests(TestCase):
    def test_context_categories(self):
        for events, expected in [
            ([], "missing"), ([event("neutral")], "neutral"),
            ([event("positive")], "positive"), ([event("negative")], "negative_material"),
            ([event("negative", age=25)], "stale"),
            ([event("negative"), event("positive", key="other")], "conflicting"),
            ([event("negative", symbol="TCS-EQ")], "missing"),
            ([event("negative", age=-1)], "missing"),
            ([event("negative", observed=AT+timedelta(seconds=1))], "missing"),
            ([event("negative", is_duplicate=True)], "missing"),
            ([event("negative"), event("negative")], "negative_material"),
        ]:
            with self.subTest(expected=expected):
                actual, eligible = classify_context(events, "INFY-EQ", AT, 24, .65)
                self.assertEqual(actual, expected)
                self.assertEqual(len(eligible), len({e["event_id"] for e in eligible}))

    def test_paired_ledgers_are_repeatable_and_fail_open(self):
        trade = dict(strategy="opening_range", symbol="INFY-EQ", entry_at=AT.isoformat(),
                     exit_at=(AT+timedelta(minutes=5)).isoformat(), gross_pnl_paise=-100,
                     net_pnl_paise=-110, entry_fee_paise=5, exit_fee_paise=5)
        report = dict(mode="PAPER ONLY", strategy=dict(session_date="2026-12-30",
                      operational_health=dict(completion_status="complete"), portfolios=dict(
                      opening_range=dict(starting_capital_paise=20000, open_positions={}, closed_trades=[trade]))))
        with patch("backend.news.shadow.ResearchService.events", return_value=dict(
                events=[event("negative")], total_matching=1)) as query:
            result = evaluate([report], None)
            self.assertEqual(result, evaluate([report], None))
            self.assertEqual(result["cumulative"]["baseline"]["net_paise"], -110)
            self.assertEqual(result["cumulative"]["shadow"]["net_paise"], 0)
            self.assertEqual(result["budget_per_book_paise"], 20000)
            self.assertEqual(query.call_args.kwargs["as_of"], trade["entry_at"])
        with patch("backend.news.shadow.ResearchService.events", side_effect=OSError):
            result = evaluate([report], None)
            self.assertEqual(result["entries"][0]["news"], "unavailable")
            self.assertEqual(result["cumulative"]["delta_paise"], 0)
