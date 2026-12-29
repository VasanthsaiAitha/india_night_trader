"""Shared read-only PAPER quote contract and offline sources."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Protocol


class PaperQuoteSource(Protocol):
    def quotes(self, symbols: Sequence[str], instruments: Mapping[str, dict]) -> list[dict]:
        """Return observed rows in the PAPER quote validator's format."""


class SyntheticPaperQuotes:
    """Generate quotes only from explicitly supplied PAPER fixture prices."""

    def __init__(self, prices_paise: Mapping[str, int], now: Callable[[], datetime]):
        self.prices_paise = prices_paise
        self.now = now

    def quotes(self, symbols: Sequence[str], instruments: Mapping[str, dict]) -> list[dict]:
        stamp = self.now().astimezone(timezone.utc).isoformat()
        rows = []
        for symbol in symbols:
            ask = self.prices_paise.get(symbol)
            if ask is None:
                continue
            bid = max(1, ask - 1)
            rows.append({
                "symbol": symbol, "timestamp": stamp,
                "bid": f"{bid / 100:.2f}", "ask": f"{ask / 100:.2f}",
                "bid_size": 100, "ask_size": 100,
            })
        return rows


class RecordedPaperQuotes:
    """Replay authorized snapshot envelopes against an injected fixture clock."""

    def __init__(self, snapshots: Iterable[Mapping], now: Callable[[], datetime]):
        self.snapshots = iter(snapshots)
        self.now = now
        self.pending = None
        self.last_observed_at = None

    def quotes(self, symbols: Sequence[str], instruments: Mapping[str, dict]) -> list[dict]:
        requested = set(symbols)
        rows = []
        while True:
            envelope = self.pending if self.pending is not None else next(self.snapshots, None)
            if envelope is None:
                return rows
            stamp = datetime.fromisoformat(envelope["observed_at"])
            if stamp.utcoffset() is None:
                raise ValueError("Recorded snapshot timestamps must be timezone-aware.")
            if self.last_observed_at is not None and stamp <= self.last_observed_at:
                raise ValueError("Recorded snapshots must be in strictly increasing receipt order.")
            if stamp > self.now():
                self.pending = envelope
                return rows
            quotes = envelope["quotes"]
            if not isinstance(quotes, list) or len(quotes) > 3000:
                raise ValueError("Invalid recorded quote batch.")
            self.last_observed_at = stamp
            self.pending = None
            rows = []
            for row in quotes:
                if not isinstance(row, Mapping) or row.get("symbol") not in requested:
                    continue
                exchange_at = datetime.fromisoformat(row["timestamp"])
                if exchange_at.utcoffset() is not None and exchange_at <= stamp:
                    rows.append(dict(row))
