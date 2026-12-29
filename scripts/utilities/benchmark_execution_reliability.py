"""Compare REST observation schedules and measure offline cache ingestion."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from math import ceil
from time import perf_counter, process_time, sleep
from types import SimpleNamespace

from backend.core.process_metrics import memory_sample
from backend.market_data.live_feed import KotakReadOnlyMarketData
from backend.market_data.streaming import QuoteCache


COUNTS = (1, 5, 14, 25, 50, 100)


def measure(count: int):
    opening = datetime(2026, 12, 29, 3, 45, tzinfo=timezone.utc)
    now = opening
    symbols = [f"S{i}" for i in range(count)]
    cache = QuoteCache(symbols, 5, now=lambda: now)
    cpu_at = process_time()
    start = perf_counter()
    latencies = []
    accepted = 0
    for second in range(300):
        now = opening + timedelta(seconds=second)
        stamp = now.isoformat()
        for symbol in symbols:
            tick = {
                "symbol": symbol, "timestamp": stamp, "bid": "100.00",
                "ask": "100.05", "bid_size": 10, "ask_size": 10,
            }
            tick_at = perf_counter()
            accepted += cache.publish(tick, 0)
            latencies.append((perf_counter() - tick_at) * 1000)
        assert len(cache.snapshot(symbols)) == count
    cpu_seconds = process_time() - cpu_at
    wall_seconds = perf_counter() - start
    latencies.sort()
    return {
        "symbols": count,
        "serial_scan_gap_model_s": round(6.5 * count + max(6.5, 5), 3),
        "one_candle_between_quotes_model_s": 13.0,
        "stream_input_gap_s": 1.0,
        "p95_cache_publish_ms": round(latencies[ceil(len(latencies) * 0.95) - 1], 4),
        "dropped": len(latencies) - accepted,
        "wall_s": round(wall_seconds, 3),
        "cpu_s": round(cpu_seconds, 3),
        "working_set_mib": round(memory_sample().get("working_set_bytes", 0) / 1024 ** 2, 1),
        "sqlite_writes": 0,
    }


def measure_rest_schedule(count: int, *, interleaved: bool):
    """Run comparable old/new scheduling policies through mocked REST transport."""
    interval = 0.0065
    opening = datetime(2026, 12, 29, 3, 45, tzinfo=timezone.utc)
    instruments = {str(index): {"symbol": f"S{index}"} for index in range(count)}
    symbols = [row["symbol"] for row in instruments.values()]
    request_starts = []
    accepted_at = []

    def transport_start():
        request_starts.append(perf_counter())
        sleep(0.001)

    def candles(*args, **kwargs):
        transport_start()
        return SimpleNamespace(
            status_code=200, json=lambda: {"status": "SUCCESS", "data": {"candles": []}},
        )

    def quotes(*, instrument_tokens, quote_type):
        transport_start()
        return [{
            "exchange_token": item["instrument_token"],
            "exchange": "nse_cm",
            "display_symbol": instruments[item["instrument_token"]]["symbol"],
            "lstup_time": int(opening.timestamp()),
            "depth": {
                "buy": [{"price": "100.00", "quantity": 10}],
                "sell": [{"price": "100.05", "quantity": 10}],
            },
        } for item in instrument_tokens]

    provider = KotakReadOnlyMarketData(
        consumer_key="synthetic", http_get=candles, now=lambda: opening,
        quotes_client_factory=lambda _: SimpleNamespace(quotes=quotes),
        min_request_interval=interval,
    )

    def scan_once():
        for token, row in instruments.items():
            provider.minute_candles(row["symbol"], token, opening.date())

    def observe_quotes():
        if len(provider.quotes(symbols, instruments)) == count:
            accepted_at.append(perf_counter())

    cpu_at, start = process_time(), perf_counter()
    observe_quotes()
    if interleaved:
        def scan_watchlist():
            for _ in range(3):
                scan_once()

        with ThreadPoolExecutor(max_workers=1) as worker:
            scan = worker.submit(scan_watchlist)
            while not scan.done():
                sleep(interval + 0.001)
                observe_quotes()
            scan.result()
        observe_quotes()
    else:
        for _ in range(3):
            scan_once()
            observe_quotes()

    return {
        "symbols": count, "schedule": "interleaved" if interleaved else "serial",
        "quote_batches": len(accepted_at), "request_starts": len(request_starts),
        "max_quote_gap_ms": round(max(b - a for a, b in zip(accepted_at, accepted_at[1:])) * 1000, 3),
        "min_transport_start_spacing_ms": round(
            min(b - a for a, b in zip(request_starts, request_starts[1:])) * 1000, 3
        ),
        "min_gate_start_spacing_ms": round(
            provider.request_spacing()["minimum_request_interval_seconds"] * 1000, 3
        ),
        "cpu_s": round(process_time() - cpu_at, 3),
        "wall_s": round(perf_counter() - start, 3),
    }


if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rest", action="store_true", help="Measure the scaled mocked REST comparison.")
    args = parser.parse_args()
    for count in COUNTS:
        if args.rest:
            for interleaved in (False, True):
                print(json.dumps(measure_rest_schedule(count, interleaved=interleaved)), flush=True)
        else:
            print(json.dumps(measure(count)), flush=True)
