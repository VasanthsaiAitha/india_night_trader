"""Shadow-only candle builder for feeds with verified trade-by-trade volume."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from backend.core.market_time import IST


@dataclass(frozen=True)
class TradeUpdate:
    at: datetime
    price_paise: int
    size: int
    cumulative_volume: int
    generation: int


@dataclass(frozen=True)
class ShadowBar:
    start: datetime
    interval_minutes: int
    open: int
    high: int
    low: int
    close: int
    volume: int
    generation: int
    source: str


class ShadowCandles:
    """Aggregate one instrument and emit only intervals with verified continuity."""

    def __init__(self, source: str, interval_minutes: int):
        if not 1 <= interval_minutes <= 375:
            raise ValueError("Choose a candle interval within the NSE cash session.")
        self.source = source
        self.interval = timedelta(minutes=interval_minutes)
        self.minutes = interval_minutes
        self.last = None
        self.forming = None
        self.complete_coverage = False
        self.missing_intervals = 0

    def ingest(self, update: TradeUpdate) -> ShadowBar | None:
        if update.at.utcoffset() is None or min(update.price_paise, update.size) <= 0:
            return None
        if update.cumulative_volume < update.size:
            return None
        at = update.at.astimezone(IST)
        opening = at.replace(hour=9, minute=15, second=0, microsecond=0)
        if not opening <= at < opening + timedelta(minutes=375):
            return None
        start = opening + ((at - opening) // self.interval) * self.interval
        previous = self.last
        if previous and (update.generation < previous.generation or update.at < previous.at):
            return None
        if update == previous:
            return None
        same_day = previous and previous.at.astimezone(IST).date() == at.date()
        continuous = bool(
            same_day and previous.generation == update.generation
            and update.cumulative_volume - previous.cumulative_volume == update.size
        )
        if same_day and previous.generation == update.generation and update.cumulative_volume == previous.cumulative_volume:
            return None
        self.last = update
        bar = self.forming
        completed = None
        price = update.price_paise
        if bar is None or bar.start != start:
            if bar is not None and same_day:
                skipped = (start - bar.start) // self.interval - 1
                if continuous and self.complete_coverage:
                    completed = bar
                else:
                    skipped += 1
                self.missing_intervals += max(0, skipped)
            self.complete_coverage = continuous or (
                not same_day and update.cumulative_volume == update.size
            )
            self.forming = ShadowBar(start, self.minutes, price, price, price, price,
                                     update.size, update.generation, self.source)
        elif continuous:
            self.forming = ShadowBar(start, self.minutes, bar.open, max(bar.high, price),
                                     min(bar.low, price), price, bar.volume + update.size,
                                     update.generation, self.source)
        else:
            self.complete_coverage = False
            self.forming = ShadowBar(start, self.minutes, price, price, price, price,
                                     update.size, update.generation, self.source)
        return completed
