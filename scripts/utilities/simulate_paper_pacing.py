"""Exercise the real read-only scheduler on a virtual clock without networking."""

import argparse
import json
from datetime import datetime, timedelta
from math import isfinite
from statistics import mean
from types import SimpleNamespace

from backend.core.market_time import IST
from backend.market_data.live_feed import KotakReadOnlyMarketData

OPEN = datetime(2026, 12, 28, 9, 15, tzinfo=IST)


def simulate(symbol_count, *, duration=375 * 60, latency=0.0, quote_lag=0.0):
    clock = 0.0
    starts = []
    scans = []
    quote_gaps = []
    quote_ages = []
    candle_ages_at_first_quote = []
    last_quote = None

    def advance(seconds):
        nonlocal clock
        clock += seconds

    def now():
        return OPEN + timedelta(seconds=clock)

    def request(kind):
        starts.append((clock, kind))
        advance(latency)

    def candles(*args, **kwargs):
        request("candle")
        completed_minutes = int(clock // 60)
        rows = []
        if completed_minutes:
            start = OPEN + timedelta(minutes=completed_minutes - 1)
            rows.append([start.isoformat(), "1", "1", "1", "1", 100])
        return SimpleNamespace(
            status_code=200, json=lambda: {"status": "SUCCESS", "data": {"candles": rows}},
        )

    def quotes(*, instrument_tokens, quote_type):
        stamped_at = int((now() - timedelta(seconds=quote_lag)).timestamp())
        request("quote")
        return [{"exchange_token": instrument["instrument_token"], "exchange": "nse_cm",
                 "display_symbol": f"S{instrument['instrument_token']}",
                 "lstup_time": stamped_at, "depth": {
                     "buy": [{"quantity": 1, "price": "1"}],
                     "sell": [{"quantity": 1, "price": "1"}],
                 }} for instrument in instrument_tokens]

    feed = KotakReadOnlyMarketData(
        consumer_key="offline", http_get=candles,
        quotes_client_factory=lambda _: SimpleNamespace(quotes=quotes),
        now=now, monotonic=lambda: clock, sleep=advance,
    )
    instruments = {str(i): {"symbol": f"S{i}"} for i in range(1, symbol_count + 1)}
    symbols = [row["symbol"] for row in instruments.values()]
    last_scan = float("-inf")
    completed_candles = []
    while clock < duration:
        if clock >= last_scan + 60 and clock < duration - 28 * 60:
            started = clock
            for token, symbol in zip(instruments, symbols):
                bars, _ = feed.minute_candles(symbol, token, OPEN.date())
                if bars:
                    completed_candles.append(bars[-1].trade_timestamp + timedelta(minutes=1))
            last_scan = clock
            scans.append(clock - started)
        if clock >= duration:
            break
        batch = feed.quotes(symbols, instruments)
        quote_ages.extend((now() - datetime.fromisoformat(row["timestamp"])).total_seconds()
                          for row in batch)
        candle_ages_at_first_quote.extend((now() - stamp).total_seconds() for stamp in completed_candles)
        completed_candles.clear()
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
        "synthetic_quote_age_mean_seconds": round(mean(quote_ages), 2) if quote_ages else None,
        "synthetic_quote_age_max_seconds": max(quote_ages, default=None),
        "candle_age_at_first_quote_mean_seconds": (
            round(mean(candle_ages_at_first_quote), 2) if candle_ages_at_first_quote else None
        ),
        "candle_age_at_first_quote_max_seconds": max(candle_ages_at_first_quote, default=None),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--latency", type=float, default=0)
    parser.add_argument("--quote-lag", type=float, default=0)
    args = parser.parse_args()
    if any(not isfinite(value) or value < 0 for value in (args.latency, args.quote_lag)):
        parser.error("Latency and quote lag must be finite nonnegative numbers")
    print(json.dumps([simulate(size, latency=args.latency, quote_lag=args.quote_lag)
                      for size in (1, 5, 10, 14, 20)], indent=2))


if __name__ == "__main__":
    main()
