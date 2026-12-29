"""Read-only Kotak market data for prospective live PAPER validation.

This module only requests public market-data endpoints with the Kotak
consumer key:

* ``historical/details`` with interval ``1min`` for today's intraday bars;
* ``NeoAPI.quotes`` for a read-only quote snapshot.

It never signs in, never calls order endpoints, never writes the historical
cache and never fabricates candles or quotes. Live PAPER validation is kept
separate from historical replay and the research holdout.
"""

from __future__ import annotations

import logging
import os
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from threading import Condition
from typing import Callable, Mapping, Optional, Sequence

import httpx

from backend.core.market_time import IST
from backend.market_data.cache import (
    Candle,
    _normalize_candle,
    _session_bounds,
    _valid_ohlc,
)

UTC = timezone.utc
log = logging.getLogger(__name__)

MINUTE_URL = "https://mis.kotaksecurities.com/market-data/1.0/historical/details"
MINUTE_INTERVAL = "1min"
LIVE_MINUTE_SOURCE = "kotak_read_only_historical_details_1min"
LIVE_QUOTE_SOURCE = "kotak_read_only_quotes"


class LiveMarketDataError(RuntimeError):
    """A read-only live market data request failed or was throttled."""


class KotakReadOnlyMarketData:
    """Consumer-key-only read-only intraday candles and quotes."""

    def __init__(
        self,
        *,
        consumer_key: Optional[str] = None,
        http_get: Optional[Callable] = None,
        quotes_client_factory: Optional[Callable] = None,
        now: Optional[Callable[[], datetime]] = None,
        # The consumer-key historical endpoint throttles at roughly 10
        # requests/minute; 6.5s spacing keeps a live watchlist scan below it.
        min_request_interval: float = 6.5,
        cooldown_seconds: float = 60.0,
        sleep: Callable[[float], None] = time.sleep,
        monotonic: Callable[[], float] = time.perf_counter,
    ):
        self._consumer_key = consumer_key
        self._http_get = http_get
        self._quotes_client_factory = quotes_client_factory
        self._now = now or (lambda: datetime.now(UTC))
        self._min_request_interval = max(0.0, float(min_request_interval))
        self._cooldown_seconds = max(1.0, float(cooldown_seconds))
        self._sleep = sleep
        self._monotonic = monotonic
        self._last_request_at: Optional[float] = None
        self._last_transport_finished: Optional[float] = None
        self._request_intervals = 0
        self._min_observed_interval = None
        self._max_observed_interval = None
        self._cooldown_until = 0.0
        self._rate_limit_count = 0
        self._candle_http_failures = 0
        self._quotes_client = None
        self._transport = Condition()
        self._in_flight = False
        self._quote_waiters = 0

    @property
    def minimum_request_interval(self) -> float:
        return self._min_request_interval

    @property
    def requests_started(self) -> int:
        return self._request_intervals + int(self._last_request_at is not None)

    # ------------------------------------------------------------- transport
    def _key(self) -> str:
        if self._consumer_key is None:
            from backend.brokers.kotak.credentials import local_credential

            self._consumer_key = local_credential(
                "NEO_CONSUMER_KEY", "", allow_prompt=False
            )
        return self._consumer_key

    @contextmanager
    def _request_slot(self, *, quote: bool = False):
        """Serialize PAPER transport calls and admit waiting quotes before candles."""
        with self._transport:
            self._quote_waiters += int(quote)
        try:
            while True:
                with self._transport:
                    if self._in_flight or (not quote and self._quote_waiters):
                        self._transport.wait()
                        continue
                    now = self._monotonic()
                    if now < self._cooldown_until:
                        remaining = self._cooldown_until - now
                        raise LiveMarketDataError(
                            f"Kotak read-only live data cooldown active ({remaining:.0f}s remaining)."
                        )
                    wait = 0.0
                    if self._last_transport_finished is not None:
                        # Completion is a conservative bound on the previous actual
                        # transport start, even if its caller was descheduled.
                        elapsed = now - self._last_transport_finished
                        wait = self._min_request_interval - elapsed
                    if wait <= 0:
                        self._record_request_start(now)
                        self._in_flight = True
                        break
                self._sleep(max(wait, 0.000001))
        finally:
            with self._transport:
                self._quote_waiters -= int(quote)
                self._transport.notify_all()
        try:
            yield
        finally:
            with self._transport:
                self._last_transport_finished = self._monotonic()
                self._in_flight = False
                self._transport.notify_all()

    def _record_request_start(self, started):
        if self._last_request_at is not None:
            interval = started - self._last_request_at
            self._request_intervals += 1
            low = self._min_observed_interval
            high = self._max_observed_interval
            self._min_observed_interval = interval if low is None else min(low, interval)
            self._max_observed_interval = interval if high is None else max(high, interval)
            log.debug("Read-only Kotak request spacing %.3fs (target %.3fs)",
                      interval, self._min_request_interval)
        self._last_request_at = started

    def _start_cooldown(self, seconds: Optional[float] = None) -> None:
        wait = self._cooldown_seconds if seconds is None else max(1.0, float(seconds))
        self._cooldown_until = self._monotonic() + wait
        self._rate_limit_count += 1

    def pacing_status(self) -> dict:
        """Return local scheduler state without touching the transport."""
        return {
            "cooldown_seconds_remaining": max(0, self._cooldown_until - self._monotonic()),
            "rate_limit_occurrences": self._rate_limit_count,
            "candle_http_failures": self._candle_http_failures,
        }

    def request_spacing(self) -> dict:
        """Report observed intervals between requests entering the transport."""
        return {
            "request_intervals_measured": self._request_intervals,
            "minimum_request_interval_seconds": self._min_observed_interval,
            "maximum_request_interval_seconds": self._max_observed_interval,
        }

    def _observed_at(self) -> str:
        value = self._now()
        if value.tzinfo is None:
            value = value.replace(tzinfo=UTC)
        return value.astimezone(UTC).isoformat()

    def _retry_after(self, response) -> Optional[float]:
        headers = getattr(response, "headers", None) or {}
        value = headers.get("Retry-After") if hasattr(headers, "get") else None
        if value is None:
            return None
        try:
            return max(1.0, float(value))
        except (TypeError, ValueError):
            try:
                deadline = parsedate_to_datetime(value)
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=UTC)
                return max(1.0, (deadline - self._now()).total_seconds())
            except (TypeError, ValueError, OverflowError):
                return None

    # --------------------------------------------------------------- candles
    def minute_candles(
        self, symbol: str, token: str, trade_date: date
    ) -> tuple[list[Candle], dict]:
        """Fetch today's read-only 1-minute bars without writing any cache."""
        if not isinstance(trade_date, date):
            raise ValueError("trade_date must be a date")
        params = {
            "neosymbol": f"nse_cm|{token}",
            "interval": MINUTE_INTERVAL,
            "fromdate": trade_date.isoformat(),
            "todate": trade_date.isoformat(),
        }
        headers = {
            "Authorization": self._key(),
            "Accept": "application/json",
        }
        with self._request_slot():
            try:
                if self._http_get is not None:
                    response = self._http_get(MINUTE_URL, params=params, headers=headers, timeout=20.0)
                else:
                    response = httpx.get(MINUTE_URL, params=params, headers=headers, timeout=20.0)
            except Exception as exc:
                raise LiveMarketDataError(
                    f"Kotak read-only live minute request failed: {type(exc).__name__}"
                ) from exc

            status_code = getattr(response, "status_code", None)
            observed_at = self._observed_at()
            if isinstance(status_code, int) and status_code >= 400:
                self._candle_http_failures += 1
            if status_code == 429:
                self._start_cooldown(self._retry_after(response))
                raise LiveMarketDataError(
                    "Kotak read-only live minute request throttled (HTTP 429)."
                )
        if status_code != 200:
            raise LiveMarketDataError(
                f"Kotak read-only live minute request returned HTTP {status_code}."
            )
        try:
            payload = response.json()
        except Exception as exc:
            raise LiveMarketDataError(
                "Kotak read-only live minute response was not valid JSON."
            ) from exc
        if not isinstance(payload, Mapping):
            raise LiveMarketDataError("Kotak read-only live minute response was malformed.")
        status = str(payload.get("status") or "").upper()
        if status != "SUCCESS":
            raise LiveMarketDataError(
                f"Kotak read-only live minute response status was {status or 'missing'}."
            )
        data = payload.get("data")
        raw_rows = data.get("candles") if isinstance(data, Mapping) else None
        if not isinstance(raw_rows, list):
            raise LiveMarketDataError("Kotak read-only live minute response had no candle list.")

        opening, closing = _session_bounds(trade_date)
        observed_time = datetime.fromisoformat(observed_at)
        candles: list[Candle] = []
        skipped = 0
        seen: set[datetime] = set()
        for row in raw_rows:
            try:
                if not isinstance(row, (list, tuple)) or len(row) < 6:
                    raise ValueError("malformed row")
                stamp = datetime.fromisoformat(str(row[0]))
                if stamp.tzinfo is None:
                    raise ValueError("missing timestamp offset")
                normalized = _normalize_candle(
                    symbol,
                    str(token),
                    {
                        "timestamp": stamp.astimezone(UTC).isoformat(),
                        "open": row[1],
                        "high": row[2],
                        "low": row[3],
                        "close": row[4],
                        "volume": row[5],
                        "unit": "rupees",
                    },
                )
                if _valid_ohlc(normalized) or normalized.trade_date != trade_date:
                    raise ValueError("invalid candle")
                if not (opening <= normalized.trade_timestamp < closing):
                    raise ValueError("outside session")
                if normalized.trade_timestamp + timedelta(minutes=1) > observed_time:
                    raise ValueError("unfinished or future minute")
                if normalized.trade_timestamp in seen:
                    raise ValueError("duplicate timestamp")
                seen.add(normalized.trade_timestamp)
                candles.append(normalized)
            except Exception:
                skipped += 1
        candles.sort(key=lambda item: item.trade_timestamp)
        provenance = {
            "source": LIVE_MINUTE_SOURCE,
            "signal_mode": "live",
            "observed_at": observed_at,
            "trade_date": trade_date.isoformat(),
            "bar_count": len(candles),
            "skipped_rows": skipped,
            "http_status": status_code,
            "interval": MINUTE_INTERVAL,
            "first_bar_at": candles[0].trade_timestamp.astimezone(IST).isoformat() if candles else None,
            "last_bar_at": candles[-1].trade_timestamp.astimezone(IST).isoformat() if candles else None,
            "first_close_inr": round(candles[0].close / 100.0, 2) if candles else None,
            "last_close_inr": round(candles[-1].close / 100.0, 2) if candles else None,
            "high_inr": round(max(item.high for item in candles) / 100.0, 2) if candles else None,
            "low_inr": round(min(item.low for item in candles) / 100.0, 2) if candles else None,
            "volume": sum(item.volume for item in candles),
            "cache_written": False,
            "holdout_touched": False,
        }
        return candles, provenance

    # ---------------------------------------------------------------- quotes
    def _quotes_api(self):
        if self._quotes_client is not None:
            return self._quotes_client
        if self._quotes_client_factory is not None:
            self._quotes_client = self._quotes_client_factory(self._key())
            return self._quotes_client
        os.environ["NEO_LOG_FILE_ENABLED"] = "false"
        from neo_api_client import NeoAPI

        self._quotes_client = NeoAPI(consumer_key=self._key(), environment="prod")
        return self._quotes_client

    @staticmethod
    def _symbol_tokens(instruments: Mapping[str, dict]) -> dict[str, str]:
        result: dict[str, str] = {}
        for key, value in (instruments or {}).items():
            if not isinstance(value, Mapping):
                continue
            symbol = value.get("symbol")
            token = value.get("token") or key
            if isinstance(symbol, str) and symbol and token is not None:
                result[symbol] = str(token)
        return result

    @staticmethod
    def _best_level(levels, choose) -> tuple[Decimal, int]:
        if not isinstance(levels, list):
            raise ValueError("missing depth side")
        parsed = []
        for level in levels:
            if not isinstance(level, Mapping):
                continue
            quantity = int(level.get("quantity", 0))
            price = Decimal(str(level.get("price")))
            if quantity > 0 and price.is_finite() and price > 0:
                parsed.append((price, quantity))
        if not parsed:
            raise ValueError("empty depth side")
        return choose(parsed)

    def quotes(
        self, symbols: Sequence[str], instruments: Mapping[str, dict]
    ) -> list[dict]:
        """Return read-only two-sided quote rows for the requested symbols."""
        requested = []
        for symbol in symbols:
            text = str(symbol)
            if text not in requested:
                requested.append(text)
        if not requested:
            return []
        by_symbol = self._symbol_tokens(instruments)
        missing = [symbol for symbol in requested if symbol not in by_symbol]
        if missing:
            raise LiveMarketDataError(
                "Symbol not in the current NSE master: " + ", ".join(missing[:5])
            )
        tokens = {symbol: by_symbol[symbol] for symbol in requested}
        symbol_by_token = {token: symbol for symbol, token in tokens.items()}
        client = self._quotes_api()
        with self._request_slot(quote=True):
            try:
                rows = client.quotes(
                    instrument_tokens=[
                        {"exchange_segment": "nse_cm", "instrument_token": token}
                        for token in tokens.values()
                    ],
                    quote_type="all",
                )
            except LiveMarketDataError:
                raise
            except Exception as exc:
                message = str(exc).lower()
                if "429" in message or "rate" in message or "throttle" in message:
                    self._start_cooldown(self._retry_after(exc))
                    raise LiveMarketDataError(
                        "Kotak read-only live quote request throttled."
                    ) from exc
                raise LiveMarketDataError(
                    f"Kotak read-only live quote request failed: {type(exc).__name__}"
                ) from exc
        if not isinstance(rows, list):
            raise LiveMarketDataError("Kotak read-only live quote response was not a list.")
        parsed: dict[str, dict] = {}
        seen: set[str] = set()
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            token = str(row.get("exchange_token"))
            symbol = symbol_by_token.get(token)
            if symbol is None:
                continue
            if symbol in seen:
                parsed.pop(symbol, None)
                continue
            seen.add(symbol)
            try:
                if row.get("exchange") != "nse_cm" or row.get("display_symbol") != symbol:
                    raise ValueError("identity mismatch")
                stamp = datetime.fromtimestamp(int(row["lstup_time"]), UTC)
                depth = row.get("depth")
                if not isinstance(depth, Mapping):
                    raise ValueError("missing depth")
                bid_price, bid_size = self._best_level(depth.get("buy"), max)
                ask_price, ask_size = self._best_level(depth.get("sell"), min)
                parsed[symbol] = {
                    "symbol": symbol,
                    "timestamp": stamp.isoformat(),
                    "bid": format(bid_price, "f"),
                    "bid_size": bid_size,
                    "ask": format(ask_price, "f"),
                    "ask_size": ask_size,
                }
            except Exception:
                continue
        if not parsed:
            raise LiveMarketDataError(
                "Kotak read-only live quote snapshot was incomplete or malformed."
            )
        return [parsed[symbol] for symbol in requested if symbol in parsed]
