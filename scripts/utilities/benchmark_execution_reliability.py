"""Compare REST observation schedules and measure offline cache ingestion."""

from datetime import datetime, timedelta, timezone
from math import ceil
from time import perf_counter, process_time

from backend.core.process_metrics import memory_sample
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


if __name__ == "__main__":
    import json

    for count in COUNTS:
        print(json.dumps(measure(count)))
