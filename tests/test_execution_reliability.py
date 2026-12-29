import asyncio
import unittest
from time import monotonic, sleep
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch
from datetime import datetime, timedelta, timezone
from threading import Event, Thread

from backend.analytics.execution_diagnostics import Observation, diagnose_long_trade
from backend.market_data.live_feed import KotakReadOnlyMarketData
from backend.market_data.quote_sources import RecordedPaperQuotes
from backend.market_data.shadow_candles import ShadowCandles, TradeUpdate
from backend.market_data.streaming import KotakStream, QuoteCache


BASE = datetime(2026, 12, 29, 3, 45, tzinfo=timezone.utc)


def quote(at=BASE):
    return {
        "symbol": "TEST-EQ", "timestamp": at.isoformat(),
        "bid": "100.00", "ask": "100.05", "bid_size": 2, "ask_size": 4,
    }


class ExecutionReliabilityTests(unittest.TestCase):
    def test_short_sleep_cannot_start_request_early(self):
        current = 0.0

        def clock():
            return current

        def early_sleep(seconds):
            nonlocal current
            current += max(seconds * 0.85, 0.00001)

        provider = KotakReadOnlyMarketData(monotonic=clock, sleep=early_sleep)
        with provider._request_slot():
            self.assertEqual(current, 0)
        with provider._request_slot(quote=True):
            self.assertGreaterEqual(current, 6.5)
        self.assertGreaterEqual(provider.request_spacing()["minimum_request_interval_seconds"], 6.5)

    def test_spacing_remains_safe_under_preemption_before_transport(self):
        current = 0.0

        def clock():
            return current

        def sleep_for(seconds):
            nonlocal current
            current += seconds

        provider = KotakReadOnlyMarketData(monotonic=clock, sleep=sleep_for)
        with provider._request_slot():
            current += 1.0
            first_transport_start = current
            current += 0.25
        with provider._request_slot(quote=True):
            self.assertGreaterEqual(current - first_transport_start, 6.5)

    def test_waiting_quote_precedes_next_candle(self):
        provider = KotakReadOnlyMarketData(min_request_interval=0)
        order = []
        quote_ready = Event()

        def request(kind):
            with provider._request_slot(quote=kind == "quote"):
                order.append(kind)

        with provider._request_slot():
            candle = Thread(target=request, args=("candle",))
            candle.start()
            # Hold the first transport request until the quote is queued.
            def observe_waiters():
                with provider._transport:
                    quote_ready.wait(0.001)
                    return provider._quote_waiters
            position = Thread(target=request, args=("quote",))
            position.start()
            for _ in range(100):
                if observe_waiters():
                    break
            else:
                self.fail("Quote worker failed to queue.")
        candle.join(1)
        position.join(1)
        self.assertEqual(order, ["quote", "candle"])

    def test_stream_generation_duplicates_staleness_and_missing_depth(self):
        elapsed = 0.0
        clock_adjustment = 0.0
        cache = QuoteCache(["TEST-EQ"], 5, now=lambda: BASE + timedelta(seconds=elapsed + clock_adjustment),
                           clock=lambda: elapsed)
        self.assertTrue(cache.publish(quote(), 0))
        self.assertFalse(cache.publish(quote(), 0))
        self.assertFalse(cache.publish(quote(BASE - timedelta(seconds=1)), 0))
        generation = cache.invalidate()
        self.assertEqual(cache.snapshot(["TEST-EQ"]), [])
        elapsed += 1
        later = quote(BASE + timedelta(seconds=1))
        self.assertFalse(cache.publish(later, 0))
        self.assertFalse(cache.publish({**later, "ask": None}, generation))
        self.assertTrue(cache.publish(later, generation))
        elapsed += 6
        self.assertFalse(cache.snapshot(["TEST-EQ"]))
        clock_adjustment = -4
        self.assertFalse(cache.snapshot(["TEST-EQ"]))

    def test_stream_reconnect_requires_new_observation(self):
        class Socket:
            trading_symbols = {"nse_cm|42": "TEST-EQ"}

            def __init__(self, disconnects):
                self.disconnects = disconnects
                self.sent = False
                self.subscriptions = 0
                self.closed = False

            async def connect(self):
                pass

            async def subscribe_depth(self, tokens):
                self.subscriptions += len(tokens)

            async def __anext__(self):
                if self.disconnects:
                    raise ConnectionError("Synthetic transport loss")
                if self.sent:
                    await asyncio.Event().wait()
                self.sent = True
                return SimpleNamespace(
                    type="scrip", instrument_token="42", exchange_segment="nse_cm",
                    trading_symbol="TEST-EQ", auction=False, last_traded_price=100.05,
                    volume_traded_today=42, last_update_time=int(datetime.now(timezone.utc).timestamp()),
                    buy=[SimpleNamespace(price=100.00, quantity=5)],
                    sell=[SimpleNamespace(price=100.05, quantity=6)],
                )

            async def close(self):
                self.closed = True

        sockets = [Socket(True), Socket(False)]
        pending = iter(sockets)
        client = SimpleNamespace(create_websocket=lambda **_: next(pending))
        sdk_models = ModuleType("neo_api_client.websocket.feed.models")
        sdk_models.WsToken = lambda exchange, token: (exchange, token)
        stream = KotakStream(client, {"TEST-EQ": "42"}, attempts=2)
        with patch.dict("sys.modules", {sdk_models.__name__: sdk_models}), patch(
                "backend.market_data.streaming.random.uniform", return_value=0):
            try:
                stream.start()
                with self.assertRaises(RuntimeError):
                    stream.start()
                deadline = monotonic() + 5
                while not stream.cache.snapshot(["TEST-EQ"]) and monotonic() < deadline:
                    sleep(0.01)
                self.assertTrue(stream.cache.snapshot(["TEST-EQ"]))
                self.assertEqual(stream.health()["reconnects"], 1)
                self.assertEqual(stream.health()["subscribed"], ("TEST-EQ",))
                self.assertEqual([socket.subscriptions for socket in sockets], [1, 1])
            finally:
                stream.close()
        self.assertFalse(stream.cache.snapshot(["TEST-EQ"]))
        self.assertTrue(all(socket.closed for socket in sockets))

    def test_silent_socket_does_not_reuse_market_data(self):
        class SilentSocket:
            async def __anext__(self):
                await asyncio.Event().wait()

        stream = KotakStream(Mock(), {"TEST-EQ": "42"}, silence_seconds=0.01)
        with self.assertRaises(TimeoutError):
            asyncio.run(stream._read_messages(SilentSocket(), 0))
        self.assertEqual(stream.cache.snapshot(["TEST-EQ"]), [])

    def test_expired_stream_authentication_stops_after_bounded_attempts(self):
        sdk_models = ModuleType("neo_api_client.websocket.feed.models")
        sdk_models.WsToken = lambda exchange, token: (exchange, token)
        client = Mock()
        client.create_websocket.side_effect = PermissionError("Synthetic expired session")
        stream = KotakStream(client, {"TEST-EQ": "42"}, attempts=2)
        with patch.dict("sys.modules", {sdk_models.__name__: sdk_models}), patch(
                "backend.market_data.streaming.random.uniform", return_value=0):
            asyncio.run(stream._receive())
        self.assertEqual(client.create_websocket.call_count, 2)
        self.assertEqual([call[0] for call in client.mock_calls], ["create_websocket", "create_websocket"])
        self.assertFalse(stream.cache.snapshot(["TEST-EQ"]))

    def test_retry_after_accepts_http_date(self):
        provider = KotakReadOnlyMarketData(now=lambda: BASE)
        response = SimpleNamespace(headers={"Retry-After": "Tue, 29 Dec 2026 03:46:00 GMT"})
        self.assertEqual(provider._retry_after(response), 60.0)

    def test_recorded_feed_does_not_emit_future_receipts(self):
        now = BASE
        arrival = BASE + timedelta(seconds=2)
        replay = RecordedPaperQuotes(
            [{"observed_at": arrival.isoformat(), "quotes": [quote()]}],
            lambda: now,
        )
        self.assertEqual(replay.quotes(["TEST-EQ"], {}), [])
        now = arrival
        self.assertEqual(replay.quotes(["TEST-EQ"], {}), [quote()])
        self.assertEqual(replay.quotes(["TEST-EQ"], {}), [])

    def test_ist_candle_requires_trade_continuity(self):
        builder = ShadowCandles("fixture", 1)
        self.assertIsNone(builder.ingest(TradeUpdate(BASE, 10000, 2, 2, 1)))
        self.assertIsNone(builder.ingest(TradeUpdate(BASE + timedelta(seconds=20), 10010, 3, 5, 1)))
        bar = builder.ingest(TradeUpdate(BASE + timedelta(minutes=1), 10005, 2, 7, 1))
        self.assertEqual((bar.start.hour, bar.start.minute, bar.close, bar.volume), (9, 15, 10010, 5))
        self.assertIsNone(builder.ingest(TradeUpdate(BASE + timedelta(minutes=3), 10000, 1, 30, 2)))
        self.assertEqual(builder.missing_intervals, 2)

    def test_diagnostics_use_observations_within_the_trade(self):
        result = diagnose_long_trade(
            quantity=2, entry_at=BASE, exit_at=BASE + timedelta(seconds=10),
            entry_paise=10000, exit_paise=9980, fee_paise=5, stop_paise=9990,
            observations=[
                Observation(BASE + timedelta(seconds=3), 9990, 9995),
                Observation(BASE + timedelta(seconds=11), 11000, 11005),
            ],
        )
        self.assertEqual(result["observed_mae_paise_per_share"], 10)
        self.assertEqual(result["exit_delay_from_observed_threshold_seconds"], 7)
        self.assertEqual(result["net_pnl_paise"], -45)
        self.assertIsNone(result["entry_spread_paise"])
        self.assertEqual(result["observed_quote_count"], 1)
