"""Replay a 15-minute opening-range strategy on synthetic one-minute candles."""

import argparse
import json
from contextlib import closing
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from backend.core.market_time import IST, timestamp
from backend.core.money import paise
from backend.core.paths import ROOT
from backend.execution.paper.engine import PaperEngine, clock, validate_config

WATCHLIST = ("TRIDENT", "YESBANK", "HCC")
MINUTE = timedelta(minutes=1)
OPENING_MINUTES = 15


@dataclass(frozen=True)
class Candle:
    open: int
    high: int
    low: int
    close: int


def candle(values, symbol):
    bar = Candle(*(paise(value) for value in values))
    if not 0 < bar.low <= min(bar.open, bar.close) <= max(bar.open, bar.close) <= bar.high:
        raise ValueError(f"Invalid OHLC prices for {symbol}.")
    return bar

def read_candles(path):
    frames = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        at = timestamp(row["at"]).astimezone(IST)
        if at.second or at.microsecond or (frames and at <= frames[-1][0]):
            raise ValueError("Candle times must be increasing and aligned to minute starts.")
        if set(row["candles"]) != set(WATCHLIST):
            raise ValueError("Each frame must contain all three supplied watchlist symbols.")
        candles = {}
        for symbol in WATCHLIST:
            prices = row["candles"][symbol]
            candles[symbol] = candle((prices[key] for key in ("open", "high", "low", "close")), symbol)
        frames.append((at, candles))
    return frames


def replay(path, output, *, cash="200", cap="25"):
    return replay_frames(read_candles(path), output, cash=cash, cap=cap)


def replay_frames(frames, output, *, cash="200", cap="25", historical=False):
    config = json.loads((ROOT / "config.example.json").read_bytes())
    if len(frames) <= OPENING_MINUTES:
        raise ValueError("Provide all opening candles and at least one later candle.")
    first = frames[0][0]
    date = first.date().isoformat()
    if historical:
        config["data_label"] = "external"
        config["sessions"] = {date: next(iter(config["sessions"].values()))}
    session = config["sessions"].get(date)
    if session is None or first.time() != clock(session["open"]):
        raise ValueError("Candles must start at the configured demo session open.")
    if any(at.date() != first.date() or at.time() >= clock(session["close"]) for at, _ in frames):
        raise ValueError("All candles must be from the same configured paper session.")
    opening = frames[:OPENING_MINUTES]
    if any(at != first + index * MINUTE for index, (at, _) in enumerate(opening)):
        raise ValueError("The first 15 minutes must be complete and consecutive.")

    cap_paise = paise(cap)
    config["starting_cash_inr"] = paise(cash) / 100
    eligible = set()
    highs = {}
    rules = {}
    for symbol in WATCHLIST:
        high = max(bars[symbol].high for _, bars in opening)
        low = min(bars[symbol].low for _, bars in opening)
        highs[symbol] = high
        ceiling = min(cap_paise - 1, high + max(1, (high - low) // 2))
        if ceiling > high:
            eligible.add(symbol)
        else:
            # Keep the symbol in the snapshot contract. The strategy never permits its entry.
            ceiling = high + 1
        target = ceiling + 2 * (ceiling - low)
        rules[symbol] = {"buy_limit": ceiling / 100, "stop": low / 100, "target": target / 100}
    config["rules"] = rules
    validate_config(config)
    output.mkdir(parents=True, exist_ok=False)

    with closing(PaperEngine(config, output / "state.sqlite3")) as engine:
        with engine.db:
            for symbol in WATCHLIST:
                if symbol not in eligible:
                    engine.event(first + OPENING_MINUTES * MINUTE, "STRATEGY", "Skipped: opening range leaves no entry below the price cap", symbol)

        streak = dict.fromkeys(WATCHLIST, 0)
        pending = set()
        attempted = set()
        previous = opening[-1][0]
        for at, bars in frames[OPENING_MINUTES:]:
            consecutive = at == previous + MINUTE
            candidates = {symbol for symbol in pending if consecutive and bars[symbol].open > highs[symbol]}
            with engine.db:
                for symbol in sorted(pending - candidates):
                    engine.event(at, "STRATEGY", "Skipped: next candle missing or opened back inside the range", symbol)
            attempted.update(pending)
            pending.clear()

            snapshot = {"id": f"range-{at.isoformat()}", "observed_at": at.isoformat(), "quotes": [
                {"symbol": symbol, "timestamp": at.isoformat(), "bid": max(1, bar.open - 1) / 100,
                 "ask": bar.open / 100, "bid_size": 100, "ask_size": 100}
                for symbol, bar in bars.items()
            ]}
            engine.process(snapshot, at, entry_symbols=candidates)
            with engine.db:
                entered = set(engine.state()["daily"].get("entered_symbols", []))
                for symbol in sorted(candidates - entered):
                    engine.event(at, "STRATEGY", "Skipped: next open did not meet the entry price, timing, or risk limits", symbol)
                breakouts_allowed = (at + MINUTE).time() < clock(session["entries_until"])
                for symbol in sorted(eligible - attempted):
                    if not consecutive:
                        streak[symbol] = 0
                    streak[symbol] = streak[symbol] + 1 if bars[symbol].close > highs[symbol] else 0
                    if streak[symbol] >= 2 and breakouts_allowed:
                        pending.add(symbol)
                        engine.event(at + MINUTE, "STRATEGY", "Breakout confirmed by two closes above the opening range", symbol)
            previous = at

        with engine.db:
            for symbol in sorted(pending):
                engine.event(previous + MINUTE, "STRATEGY", "Skipped: no next candle available", symbol)
            for symbol in sorted(eligible - attempted - pending):
                engine.event(previous + MINUTE, "STRATEGY", "Skipped: no confirmed breakout before the entry cutoff", symbol)
        return engine.report_data() if historical else engine.report(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=ROOT / "data/opening_range_candles.jsonl")
    parser.add_argument("--output", required=True, type=Path, help="Fresh output directory")
    parser.add_argument("--cash", default="200", help="Starting paper cash in INR")
    parser.add_argument("--price-cap", default="25", help="Exclusive simulated entry price cap in INR")
    args = parser.parse_args()
    try:
        report = replay(args.input, args.output, cash=args.cash, cap=args.price_cap)
    except (KeyError, OSError, TypeError, ValueError) as exc:
        parser.exit(1, f"Replay stopped: {exc}\n")
    print(f"PAPER ONLY: {len(report['fills'])} simulated fills. Report: {args.output / 'report.html'}")
