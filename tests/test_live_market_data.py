"""Mocked tests for live_market_data.py (read-only Kotak market data).

All HTTP/SDK boundaries are replaced with in-memory fakes. No real network,
credential, cache write or order endpoint is used.
"""

from __future__ import annotations

import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from live_market_data import (
    LIVE_MINUTE_SOURCE,
    KotakReadOnlyMarketData,
    LiveMarketDataError,
)

UTC = timezone.utc
TRADE_DATE = date(2026, 12, 24)
SYMBOL = "TEST-EQ"
TOKEN = "12345"
INSTRUMENTS = {
    TOKEN: {"symbol": SYMBOL, "token": TOKEN, "name": "TEST LIMITED"},
}


class FakeHTTPResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeMonotonic:
    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


class FakeQuotesClient:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []
        self.error = None

    def quotes(self, **kwargs):
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return self.rows


def minute_row(timestamp, close="1231.60"):
    return [
        timestamp, "1231.10", "1232.00", "1230.90", close, "1000",
    ]


class MinuteCandlesTests(unittest.TestCase):
    def test_minute_candles_parse_partial_session_with_provenance(self):
        calls = []

        def http_get(url, **kwargs):
            calls.append((url, kwargs))
            return FakeHTTPResponse({
                "status": "SUCCESS",
                "data": {
                    "candles": [
                        minute_row("2026-12-24T09:15:00+05:30"),
                        minute_row("2026-12-24T09:16:00+05:30", "1231.90"),
                    ],
                },
            })

        clock = FakeMonotonic()
        provider = KotakReadOnlyMarketData(
            consumer_key="test-consumer-key",
            http_get=http_get,
            min_request_interval=0,
            monotonic=clock,
            sleep=clock.sleep,
            now=lambda: datetime(2026, 12, 24, 4, 0, tzinfo=UTC),
        )
        bars, provenance = provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(len(bars), 2)
        self.assertEqual(bars[0].symbol, SYMBOL)
        self.assertEqual(str(bars[0].token), TOKEN)
        self.assertEqual(bars[0].trade_date, TRADE_DATE)
        self.assertEqual(bars[0].open, 123110)
        self.assertEqual(bars[0].close, 123160)
        self.assertEqual(bars[1].close, 123190)
        self.assertEqual(bars[0].trade_timestamp, datetime(2026, 12, 24, 3, 45, tzinfo=UTC))
        self.assertEqual(provenance["source"], LIVE_MINUTE_SOURCE)
        self.assertEqual(provenance["signal_mode"], "live")
        self.assertEqual(provenance["trade_date"], "2026-12-24")
        self.assertEqual(provenance["bar_count"], 2)
        self.assertEqual(provenance["skipped_rows"], 0)
        self.assertEqual(provenance["first_close_inr"], 1231.6)
        self.assertEqual(provenance["last_close_inr"], 1231.9)
        self.assertEqual(provenance["volume"], 2000)
        self.assertFalse(provenance["cache_written"])
        self.assertFalse(provenance["holdout_touched"])
        self.assertTrue(provenance["first_bar_at"].startswith("2026-12-24T09:15:00+05:30"))
        self.assertTrue(provenance["last_bar_at"].startswith("2026-12-24T09:16:00+05:30"))
        self.assertEqual(len(calls), 1)
        url, kwargs = calls[0]
        self.assertTrue(url.endswith("/market-data/1.0/historical/details"))
        self.assertEqual(kwargs["params"], {
            "neosymbol": f"nse_cm|{TOKEN}",
            "interval": "1min",
            "fromdate": "2026-12-24",
            "todate": "2026-12-24",
        })
        self.assertEqual(kwargs["headers"]["Authorization"], "test-consumer-key")
        self.assertNotIn("order", url.lower())

    def test_only_completed_minutes_reach_strategy_evaluation(self):
        rows = [minute_row(f"2026-12-24T09:{minute}:00+05:30") for minute in (15, 16, 17)]
        provider = KotakReadOnlyMarketData(
            consumer_key="test-consumer-key",
            http_get=lambda *args, **kwargs: FakeHTTPResponse(
                {"status": "SUCCESS", "data": {"candles": rows}}
            ),
            now=lambda: datetime(2026, 12, 24, 3, 46, 30, tzinfo=UTC),
        )
        bars, provenance = provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual([bar.trade_timestamp.minute for bar in bars], [45])
        self.assertEqual(provenance["skipped_rows"], 2)

    def test_minute_candles_reject_malformed_rows_without_fabricating(self):
        rows = [
            minute_row("2026-12-24T09:15:00+05:30"),
            ["2026-12-24T09:16:00", "1", "1", "1", "1", "1"],  # naive timestamp
            minute_row("2026-12-24T09:15:00+05:30"),  # duplicate timestamp
            minute_row("2026-12-23T09:16:00+05:30"),  # wrong date
            minute_row("2026-12-24T15:30:00+05:30"),  # outside session
            ["short row"],
            "not-a-row",
        ]
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            http_get=lambda *args, **kwargs: FakeHTTPResponse({
                "status": "SUCCESS", "data": {"candles": rows},
            }),
            min_request_interval=0,
        )
        bars, provenance = provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(len(bars), 1)
        self.assertEqual(provenance["bar_count"], 1)
        self.assertEqual(provenance["skipped_rows"], 6)
        self.assertFalse(provenance["cache_written"])

    def test_minute_candles_reject_failed_or_malformed_responses(self):
        cases = [
            FakeHTTPResponse({}, status_code=424),
            FakeHTTPResponse({}, status_code=503),
            FakeHTTPResponse({"status": "FAILURE", "data": {}}),
            FakeHTTPResponse({"status": "SUCCESS", "data": {}}),
            FakeHTTPResponse({"status": "SUCCESS", "data": {"candles": None}}),
            FakeHTTPResponse(ValueError("not json")),
            FakeHTTPResponse(["not", "a", "mapping"]),
        ]
        for response in cases:
            with self.subTest(response=response):
                provider = KotakReadOnlyMarketData(
                    consumer_key="test-key",
                    http_get=lambda *args, response=response, **kwargs: response,
                    min_request_interval=0,
                )
                with self.assertRaises(LiveMarketDataError):
                    provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)

    def test_minute_candles_recovers_after_transport_error(self):
        for failure in (TimeoutError(), ConnectionError()):
            with self.subTest(failure=type(failure).__name__):
                attempts = iter([failure, FakeHTTPResponse({
                    "status": "SUCCESS", "data": {"candles": [
                        minute_row("2026-12-24T09:15:00+05:30")
                    ]},
                })])

                def get(*args, **kwargs):
                    answer = next(attempts)
                    if isinstance(answer, Exception):
                        raise answer
                    return answer

                provider = KotakReadOnlyMarketData(
                    consumer_key="test-key", http_get=get, min_request_interval=0,
                    now=lambda: datetime(2026, 12, 24, 4, 0, tzinfo=UTC),
                )
                with self.assertRaisesRegex(LiveMarketDataError, type(failure).__name__):
                    provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
                self.assertEqual(len(provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)[0]), 1)

    def test_minute_candles_429_starts_cooldown_without_further_requests(self):
        calls = []
        responses = [
            FakeHTTPResponse({}, status_code=429, headers={"Retry-After": "30"}),
            FakeHTTPResponse({}, status_code=429, headers={"Retry-After": "45"}),
            FakeHTTPResponse({
                "status": "SUCCESS",
                "data": {"candles": [minute_row("2026-12-24T09:15:00+05:30")]},
            }),
        ]

        def http_get(*args, **kwargs):
            calls.append(1)
            return responses[min(len(calls) - 1, len(responses) - 1)]

        clock = FakeMonotonic()
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            http_get=http_get,
            min_request_interval=0,
            monotonic=clock,
            sleep=clock.sleep,
        )
        with self.assertRaisesRegex(LiveMarketDataError, "429"):
            provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(len(calls), 1)
        with self.assertRaisesRegex(LiveMarketDataError, "cooldown active"):
            provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(len(calls), 1)
        self.assertEqual(provider.pacing_status(), {
            "cooldown_seconds_remaining": 30, "rate_limit_occurrences": 1,
            "candle_http_failures": 1,
        })
        clock.now += 31
        with self.assertRaisesRegex(LiveMarketDataError, "429"):
            provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(provider.pacing_status(), {
            "cooldown_seconds_remaining": 45, "rate_limit_occurrences": 2,
            "candle_http_failures": 2,
        })
        with self.assertRaisesRegex(LiveMarketDataError, "cooldown active"):
            provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(len(calls), 2)
        clock.now += 46
        bars, _ = provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(len(bars), 1)
        self.assertEqual(len(calls), 3)
        self.assertEqual(provider.pacing_status()["cooldown_seconds_remaining"], 0)

    def test_minute_candles_pace_request_interval(self):
        clock = FakeMonotonic()
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            http_get=lambda *args, **kwargs: FakeHTTPResponse({
                "status": "SUCCESS",
                "data": {"candles": [minute_row("2026-12-24T09:15:00+05:30")]},
            }),
            min_request_interval=0.75,
            monotonic=clock,
            sleep=clock.sleep,
        )
        provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(clock.sleeps, [0.75])
        self.assertEqual(provider.request_spacing(), {
            "request_intervals_measured": 1,
            "minimum_request_interval_seconds": 0.75,
            "maximum_request_interval_seconds": 0.75,
        })

    def test_default_pacing_stays_below_historical_rate_limit(self):
        clock = FakeMonotonic()
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            http_get=lambda *args, **kwargs: FakeHTTPResponse({
                "status": "SUCCESS",
                "data": {"candles": [minute_row("2026-12-24T09:15:00+05:30")]},
            }),
            monotonic=clock,
            sleep=clock.sleep,
        )
        provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        provider.minute_candles(SYMBOL, TOKEN, TRADE_DATE)
        self.assertEqual(clock.sleeps, [6.5])

    def test_minute_candles_requires_date(self):
        provider = KotakReadOnlyMarketData(consumer_key="test-key")
        with self.assertRaises(ValueError):
            provider.minute_candles(SYMBOL, TOKEN, "2026-12-24")


class QuoteTests(unittest.TestCase):
    def make_quote_row(self, **overrides):
        row = {
            "exchange_token": TOKEN,
            "exchange": "nse_cm",
            "display_symbol": SYMBOL,
            "lstup_time": int(datetime(2026, 12, 24, 7, 0, tzinfo=UTC).timestamp()),
            "depth": {
                "buy": [
                    {"price": "100.10", "quantity": "5"},
                    {"price": "100.50", "quantity": "10"},
                    {"price": "100.40", "quantity": "0"},
                ],
                "sell": [
                    {"price": "101.10", "quantity": "7"},
                    {"price": "100.80", "quantity": "3"},
                ],
            },
        }
        row.update(overrides)
        return row

    def test_quotes_normalizes_best_depth_and_identity(self):
        fake = FakeQuotesClient([self.make_quote_row()])
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            quotes_client_factory=lambda key: fake,
            min_request_interval=0,
        )
        rows = provider.quotes([SYMBOL], INSTRUMENTS)
        self.assertEqual(rows, [{
            "symbol": SYMBOL,
            "timestamp": "2026-12-24T07:00:00+00:00",
            "bid": "100.50",
            "bid_size": 10,
            "ask": "100.80",
            "ask_size": 3,
        }])
        self.assertEqual(fake.calls, [{
            "instrument_tokens": [
                {"exchange_segment": "nse_cm", "instrument_token": TOKEN},
            ],
            "quote_type": "all",
        }])

    def test_quotes_reject_missing_symbol_and_incomplete_or_mismatched_rows(self):
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            quotes_client_factory=lambda key: FakeQuotesClient([]),
            min_request_interval=0,
        )
        with self.assertRaisesRegex(LiveMarketDataError, "not in the current NSE master"):
            provider.quotes(["MISSING-EQ"], INSTRUMENTS)

        bad_rows = [
            [],
            [self.make_quote_row(exchange="bse_cm")],
            [self.make_quote_row(display_symbol="OTHER-EQ")],
            [self.make_quote_row(exchange_token="999")],
            [self.make_quote_row(depth={})],
            [self.make_quote_row(depth={"buy": [], "sell": [{"price": "1", "quantity": "1"}]})],
            [self.make_quote_row(depth={"buy": [{"price": "x", "quantity": "1"}],
                                        "sell": [{"price": "1", "quantity": "1"}]})],
        ]
        for rows in bad_rows:
            with self.subTest(rows=rows):
                fake = FakeQuotesClient(rows)
                provider = KotakReadOnlyMarketData(
                    consumer_key="test-key",
                    quotes_client_factory=lambda key, fake=fake: fake,
                    min_request_interval=0,
                )
                with self.assertRaises(LiveMarketDataError):
                    provider.quotes([SYMBOL], INSTRUMENTS)

        # Duplicate rows for the requested symbol are rejected as incomplete.
        fake = FakeQuotesClient([self.make_quote_row(), self.make_quote_row()])
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            quotes_client_factory=lambda key: fake,
            min_request_interval=0,
        )
        with self.assertRaisesRegex(LiveMarketDataError, "incomplete or malformed"):
            provider.quotes([SYMBOL], INSTRUMENTS)

    def test_quotes_discard_duplicate_symbol_without_fabricating_missing_quotes(self):
        instruments = {
            "1": {"symbol": "AAA-EQ", "token": "1"},
            "2": {"symbol": "BBB-EQ", "token": "2"},
        }
        rows = [
            self.make_quote_row(exchange_token="1", display_symbol="AAA-EQ"),
            self.make_quote_row(exchange_token="1", display_symbol="AAA-EQ"),
        ]
        fake = FakeQuotesClient(rows)
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            quotes_client_factory=lambda key: fake,
            min_request_interval=0,
        )
        with self.assertRaises(LiveMarketDataError):
            provider.quotes(["AAA-EQ", "BBB-EQ"], instruments)
        fake.rows.append(self.make_quote_row(exchange_token="2", display_symbol="BBB-EQ"))
        accepted = provider.quotes(["AAA-EQ", "BBB-EQ"], instruments)
        self.assertEqual([row["symbol"] for row in accepted], ["BBB-EQ"])
        fake.rows = fake.rows[-1:]
        accepted = provider.quotes(["AAA-EQ", "BBB-EQ"], instruments)
        self.assertEqual([row["symbol"] for row in accepted], ["BBB-EQ"])

    def test_quotes_throttle_error_starts_cooldown(self):
        fake = FakeQuotesClient([])
        fake.error = RuntimeError("HTTP 429 rate limit")
        clock = FakeMonotonic()
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            quotes_client_factory=lambda key: fake,
            min_request_interval=0,
            monotonic=clock,
            sleep=clock.sleep,
        )
        with self.assertRaisesRegex(LiveMarketDataError, "throttled"):
            provider.quotes([SYMBOL], INSTRUMENTS)
        self.assertEqual(len(fake.calls), 1)
        with self.assertRaisesRegex(LiveMarketDataError, "cooldown active"):
            provider.quotes([SYMBOL], INSTRUMENTS)
        self.assertEqual(len(fake.calls), 1)

    def test_quotes_requires_known_symbols_and_returns_empty_for_empty_request(self):
        fake = FakeQuotesClient([])
        provider = KotakReadOnlyMarketData(
            consumer_key="test-key",
            quotes_client_factory=lambda key: fake,
            min_request_interval=0,
        )
        self.assertEqual(provider.quotes([], INSTRUMENTS), [])
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
