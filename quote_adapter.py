"""Publish a paper-engine snapshot from one batch of offline quote messages."""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from backend.core.market_time import UTC, timestamp
from backend.core.file_io import atomic_write, canonical, retry_windows_file_access
from backend.core.money import paise


def publish_disconnect(output, *, observed_at):
    """Replace any unread snapshot immediately when the feed disconnects."""
    timestamp(observed_at.isoformat())
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(output, canonical({"feed_status": "disconnected", "observed_at": observed_at.isoformat()}))


def publish_snapshot(messages, instruments, output, *, observed_at):
    """Map one quote per configured instrument and atomically publish the batch."""
    if not instruments or any(
        not isinstance(symbol, str) or not symbol for symbol in instruments.values()
    ) or len(set(instruments.values())) != len(instruments):
        raise ValueError("Configure a unique symbol for each instrument.")

    quotes = {}
    for message in messages:
        instrument = message["instrument_id"]
        if instrument not in instruments:
            continue
        if instrument in quotes:
            raise ValueError(f"Duplicate quote for instrument {instrument}.")

        quote = {key: message[key] for key in ("timestamp", "bid", "ask", "bid_size", "ask_size")}
        timestamp(quote["timestamp"])
        quote["received_at"] = message.get("received_at", observed_at.isoformat())
        timestamp(quote["received_at"])
        if not 0 < paise(quote["bid"]) <= paise(quote["ask"]):
            raise ValueError(f"Invalid bid/ask for instrument {instrument}.")
        for size in (quote["bid_size"], quote["ask_size"]):
            if type(size) is not int or size < 0:
                raise ValueError(f"Invalid quote size for instrument {instrument}.")
        quote["symbol"] = instruments[instrument]
        quotes[instrument] = quote

    if quotes.keys() != instruments.keys():
        raise ValueError("Incomplete watchlist snapshot.")

    try:
        previous = json.loads(retry_windows_file_access(lambda: output.read_text(encoding="utf-8")))
    except FileNotFoundError:
        previous = {}
    if previous.get("feed_status") == "disconnected":
        disconnected_at = timestamp(previous["observed_at"])
        if any(timestamp(quote["timestamp"]) <= disconnected_at
               or timestamp(quote["received_at"]) <= disconnected_at for quote in quotes.values()):
            raise ValueError("Waiting for fresh quotes after disconnect.")

    snapshot = {
        "id": str(uuid4()),
        "feed_status": "ready",
        "observed_at": observed_at.isoformat(),
        "quotes": [quotes[instrument] for instrument in instruments],
    }
    timestamp(snapshot["observed_at"])
    output.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(output, canonical(snapshot))
    return snapshot


class QuoteBatchPublisher:
    """Collect normalized updates from one connection for the paper watch loop."""

    def __init__(self, instruments, output, *, max_quote_age_seconds):
        self.instruments = dict(instruments)
        self.output = output
        self.max_quote_age_seconds = max_quote_age_seconds
        self.pending = {}
        self.last_published = {}
        self.disconnected_at = None

    def disconnect(self, *, received_at):
        self.pending.clear()
        self.disconnected_at = received_at
        publish_disconnect(self.output, observed_at=received_at)

    def receive(self, message, *, received_at):
        instrument = message["instrument_id"]
        if instrument not in self.instruments:
            return None

        now = timestamp(received_at.isoformat())
        source = timestamp(message["timestamp"])
        age = (now - source).total_seconds()
        if not 0 <= age <= self.max_quote_age_seconds:
            return None
        if self.disconnected_at is not None and source <= self.disconnected_at:
            return None
        latest = self.pending.get(instrument)
        previous = timestamp(latest["timestamp"]) if latest else self.last_published.get(instrument)
        if previous is not None and source < previous:
            return None
        if instrument in self.last_published and source <= self.last_published[instrument]:
            return None

        self.pending[instrument] = {**message, "received_at": now.isoformat()}
        if self.pending.keys() != self.instruments.keys():
            return None
        if any(
            (now - timestamp(quote["timestamp"])).total_seconds() > self.max_quote_age_seconds
            for quote in self.pending.values()
        ):
            return None

        snapshot = publish_snapshot(self.pending.values(), self.instruments, self.output, observed_at=now)
        self.last_published.update(
            (instrument, timestamp(quote["timestamp"])) for instrument, quote in self.pending.items()
        )
        self.pending.clear()
        return snapshot

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disconnect", action="store_true", help="Publish a disconnect marker")
    parser.add_argument("--instruments", type=Path, help="JSON object mapping instrument IDs to symbols")
    parser.add_argument("--input", type=Path, help="JSON array of offline quote messages")
    parser.add_argument("--output", required=True, type=Path, help="Snapshot file to publish")
    args = parser.parse_args()
    if not args.disconnect and (args.instruments is None or args.input is None):
        parser.error("--instruments and --input are required for quote batches")
    try:
        if args.disconnect:
            publish_disconnect(args.output, observed_at=datetime.now(UTC))
            print(f"Published disconnect status to {args.output}")
            sys.exit(0)
        instruments = json.loads(args.instruments.read_text(encoding="utf-8"))
        messages = json.loads(args.input.read_text(encoding="utf-8"))
        if not isinstance(instruments, dict) or not isinstance(messages, list):
            raise ValueError("Expected an instrument mapping and an array of quote messages.")
        snapshot = publish_snapshot(messages, instruments, args.output, observed_at=datetime.now(UTC))
    except (KeyError, OSError, TypeError, ValueError) as exc:
        print(f"Snapshot rejected: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"Published {len(snapshot['quotes'])} paper quotes to {args.output}")
