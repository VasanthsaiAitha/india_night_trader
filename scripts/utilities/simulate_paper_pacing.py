"""Exercise the real read-only scheduler on a virtual clock without networking."""

import argparse
import json
from datetime import date
from statistics import mean
from types import SimpleNamespace

from backend.market_data.live_feed import KotakReadOnlyMarketData


def simulate(symbol_count, *, duration=375 * 60, latency=0.0):
    clock = 0.0
    starts = []
    scans = []
    quote_gaps = []
    last_quote = None

    def advance(seconds):
        nonlocal clock
        clock += seconds

    def request(kind):
        starts.append((clock, kind))
        advance(latency)

    def candles(*args, **kwargs):
        request("candle")
        return SimpleNamespace(
            status_code=200, json=lambda: {"status": "SUCCESS", "data": {"candles": []}},
        )

    def quotes(*args, **kwargs):
        request("quote")
        return [{"exchange_token": "1", "exchange": "nse_cm", "display_symbol": "S1",
                 "lstup_time": 1, "depth": {
                     "buy": [{"quantity": 1, "price": "1"}],
                     "sell": [{"quantity": 1, "price": "1"}],
                 }}]

    feed = KotakReadOnlyMarketData(
        consumer_key="offline", http_get=candles,
        quotes_client_factory=lambda _: SimpleNamespace(quotes=quotes),
        monotonic=lambda: clock, sleep=advance,
    )
    instruments = {str(i): {"symbol": f"S{i}"} for i in range(1, symbol_count + 1)}
    symbols = [row["symbol"] for row in instruments.values()]
    last_scan = float("-inf")
    while clock < duration:
        if clock >= last_scan + 60 and clock < duration - 28 * 60:
            started = clock
            for token, symbol in zip(instruments, symbols):
                feed.minute_candles(symbol, token, date(2026, 12, 28))
            last_scan = clock
            scans.append(clock - started)
        if clock >= duration:
            break
        feed.quotes(symbols, instruments)
        if last_quote is not None:
            quote_gaps.append(clock - last_quote)
        last_quote = clock
        advance(5)

    requests = [(at, kind) for at, kind in starts if at < duration]
    first = peak = 0
    for last, (at, _) in enumerate(requests):
        while at - requests[first][0] >= 60:
            first += 1
        peak = max(peak, last - first + 1)
    return {
        "symbols": symbol_count,
        "requests_per_minute": round(len(requests) * 60 / duration, 2),
        "peak_requests_in_60_seconds": peak,
        "candle_requests_per_symbol": len(scans),
        "quote_batches": sum(kind == "quote" for _, kind in requests),
        "scan_mean_seconds": round(mean(scans), 2) if scans else None,
        "scan_max_seconds": max(scans, default=None),
        "quote_gap_mean_seconds": round(mean(quote_gaps), 2) if quote_gaps else None,
        "quote_gap_max_seconds": max(quote_gaps, default=None),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latency", type=float, default=0)
    args = parser.parse_args()
    if args.latency < 0:
        parser.error("--latency must be nonnegative")
    print(json.dumps([simulate(size, latency=args.latency)
                      for size in (1, 5, 10, 14, 20)], indent=2))


if __name__ == "__main__":
    main()
