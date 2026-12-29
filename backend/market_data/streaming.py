"""Bounded PAPER quote cache and opt-in Kotak SFeed transport."""

import asyncio
import logging
import math
import random
from collections import deque
from datetime import datetime, timezone
from threading import Event, Lock, Thread
from time import perf_counter

from backend.core.money import paise


log = logging.getLogger(__name__)
UTC = timezone.utc


class QuoteCache:
    def __init__(self, symbols, max_age, *, now=lambda: datetime.now(UTC), clock=perf_counter):
        self.symbols = frozenset(symbols)
        self.max_age = max_age
        self.now = now
        self.clock = clock
        self.lock = Lock()
        self.generation = 0
        self.rows = {}
        self.watermarks = {}
        self.gaps = deque(maxlen=4096)
        self.maximum_gap = None

    def invalidate(self):
        with self.lock:
            self.generation += 1
            self.rows.clear()
            return self.generation

    def publish(self, row, generation):
        """Accept a complete two-sided quote from the current connection."""
        try:
            symbol = row["symbol"]
            stamp = datetime.fromisoformat(row["timestamp"])
            bid, ask = paise(row["bid"]), paise(row["ask"])
            if symbol not in self.symbols or not 0 < bid <= ask:
                return False
            if any(type(row[key]) is not int or row[key] <= 0 for key in ("bid_size", "ask_size")):
                return False
            received_at = self.now()
            if not 0 <= (received_at - stamp).total_seconds() <= self.max_age:
                return False
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return False
        received = self.clock()
        with self.lock:
            prior = self.watermarks.get(symbol)
            if generation != self.generation or (prior and stamp <= prior[0]):
                return False
            if prior:
                gap = received - prior[1]
                self.gaps.append(gap)
                self.maximum_gap = gap if self.maximum_gap is None else max(gap, self.maximum_gap)
            self.watermarks[symbol] = (stamp, received)
            self.rows[symbol] = {
                **row, "received_at": received_at.isoformat(),
                "receipt_monotonic": received, "generation": generation,
            }
        return True

    def snapshot(self, symbols):
        now, elapsed = self.now(), self.clock()
        with self.lock:
            return [
                dict(self.rows[symbol]) for symbol in symbols
                if symbol in self.rows
                and 0 <= elapsed - self.rows[symbol]["receipt_monotonic"] <= self.max_age
                and 0 <= (now - self.watermarks[symbol][0]).total_seconds() <= self.max_age
            ]

    def health(self):
        now = self.now()
        with self.lock:
            ages = {symbol: (now - stamp).total_seconds()
                    for symbol, (stamp, _) in self.watermarks.items()}
            gaps = sorted(self.gaps)
            return {
                "generation": self.generation,
                "quote_age_by_symbol": ages,
                "maximum_quote_gap_seconds": self.maximum_gap,
                "quote_interval_percentiles": {
                    f"p{p}": gaps[math.ceil(len(gaps) * p / 100) - 1] if gaps else None
                    for p in (50, 95, 99)
                },
            }


class KotakStream:
    """Read market depth using an already authenticated SDK client."""

    def __init__(self, client, instruments, *, max_age=5, silence_seconds=15, attempts=6):
        if not 0 < len(instruments) <= 3000 or len(set(instruments.values())) != len(instruments):
            raise ValueError("Select unique NSE cash tokens within the SDK subscription limit.")
        self.client = client
        self.by_token = {token: symbol for symbol, token in instruments.items()}
        self.cache = QuoteCache(instruments, max_age)
        self.silence_seconds = silence_seconds
        self.attempts = attempts
        self.stop_event = Event()
        self.changed = Event()
        self.lock = Lock()
        self.worker = None
        self.state = "idle"
        self.subscribed = ()
        self.reconnects = 0

    def start(self):
        with self.lock:
            if self.worker is not None:
                raise RuntimeError("Kotak market stream instances are single-use.")
            self.worker = Thread(target=self._run, name="paper-kotak-stream", daemon=True)
            self.worker.start()

    def close(self):
        self.stop_event.set()
        self.cache.invalidate()
        if self.worker is not None:
            self.worker.join()

    def _run(self):
        try:
            asyncio.run(self._receive())
        finally:
            self._set_state("stopped" if self.stop_event.is_set() else "unavailable")

    def _set_state(self, state, subscribed=()):
        with self.lock:
            self.state = state
            self.subscribed = subscribed
        self.changed.set()

    async def _receive(self):
        from neo_api_client.websocket.feed.models import WsToken

        tokens = [WsToken("nse_cm", token) for token in self.by_token]
        for attempt in range(self.attempts):
            if self.stop_event.is_set():
                break
            with self.lock:
                self.reconnects = attempt
            self._set_state("connecting")
            generation = self.cache.invalidate()
            try:
                async with asyncio.timeout(20):
                    ws = self.client.create_websocket(max_reconnect_attempts=0)
                    await ws.connect()
                    try:
                        await ws.subscribe_depth(tokens)
                    except BaseException:
                        await ws.close()
                        raise
                try:
                    self._set_state("connected", tuple(
                        symbol for token, symbol in self.by_token.items()
                        if f"nse_cm|{token}" in ws.trading_symbols
                    ))
                    await self._read_messages(ws, generation)
                finally:
                    self.cache.invalidate()
                    await ws.close()
            except Exception as exc:
                log.warning("PAPER Kotak market stream interrupted (%s)", type(exc).__name__)
            finally:
                self.cache.invalidate()
            if attempt + 1 < self.attempts and not self.stop_event.is_set():
                self._set_state("reconnecting")
                delay = min(20, 2 ** attempt) * random.uniform(0.75, 1.25)
                await asyncio.to_thread(self.stop_event.wait, delay)

    async def _read_messages(self, ws, generation):
        last_usable = perf_counter()
        pending = asyncio.create_task(anext(ws))
        try:
            while not self.stop_event.is_set():
                done, _ = await asyncio.wait((pending,), timeout=0.25)
                if done:
                    update = self._normalize(pending.result())
                    if update is not None and self.cache.publish(update, generation):
                        last_usable = perf_counter()
                        self.changed.set()
                    pending = asyncio.create_task(anext(ws))
                if perf_counter() - last_usable >= self.silence_seconds:
                    raise TimeoutError("No fresh executable market data from SFeed")
        finally:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)

    def _normalize(self, tick):
        try:
            token = tick.instrument_token
            if tick.type != "scrip" or tick.exchange_segment != "nse_cm":
                return None
            if not tick.trading_symbol or tick.auction:
                return None
            bids = [level for level in tick.buy if level.price > 0 and level.quantity > 0]
            asks = [level for level in tick.sell if level.price > 0 and level.quantity > 0]
            bid = max(bids, key=lambda level: level.price)
            ask = min(asks, key=lambda level: level.price)
            return {
                "symbol": self.by_token[token], "token": token, "exchange": "nse_cm",
                "timestamp": datetime.fromtimestamp(tick.last_update_time, UTC).isoformat(),
                "bid": str(bid.price), "ask": str(ask.price),
                "bid_size": bid.quantity, "ask_size": ask.quantity,
                "last_traded_price": tick.last_traded_price, "volume": tick.volume_traded_today,
                "source": "kotak_sfeed_depth",
            }
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError, OSError):
            return None

    def quotes(self, symbols, instruments):
        return self.cache.snapshot(symbols)

    def health(self):
        with self.lock:
            status = {"state": self.state, "subscribed": self.subscribed, "reconnects": self.reconnects}
        return {**status, **self.cache.health()}
