"""Bounded, read-only dashboard pilot for Kotak historical candles.

Supports two modes:
- **daily-only** (default): Downloads daily candles for stock ranking. Uses
  at most 180 calendar days per request (Kotak documented limit for D interval).
  Never requests one-minute data. Suitable for gradual expansion to 5, 10, 40 stocks.
- **full**: Downloads both daily and one-minute candles for strategy comparison.
  Requires separate rate-limit budget for each interval.

Kotak Historical Data API limits (from official documentation):
- Daily (D): max 180 days per request
- 1min/3min/5min: max 30 days per request
- 10min/15min: max 60 days per request
- 30min/60min: max 90 days per request
- Weekly (W): max 180 days per request
"""

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from threading import Lock, Thread

from backtest import DEFAULT_HOLDOUT_FROM
from compare_strategies import compare_strategies
from kotak_live import LiveCheckError
from live_execution import IST, NSE_CALENDAR
from market_data_cache import HistoricalCache, PRICE_UNIT_RUPEES, _session_bounds
from market_ranking import MarketRanker

SOURCE = "kotak_dashboard_history"
SAMPLE_SIZE = 40
BATCH_SIZES = (1, 5, 10, 20, SAMPLE_SIZE)
# A daily series may treat isolated broker-omitted trading days as confirmed
# absences only when the returned bars still cover at least this fraction of
# the expected window. This prevents an empty/broken response from passing.
MIN_DAILY_COVERAGE_FOR_ABSENCES = 0.80
# Trade-minute responses may omit minutes with no trades. A session's no-trade
# minutes are eligible for confirmation only when the returned minute bars
# reconcile with the cached daily bar: high/low must match exactly and summed
# volume must stay within this relative tolerance of the daily volume.
MINUTE_VOLUME_TOLERANCE = 0.01

# Kotak documented maximum date ranges per interval (calendar days).
KOTAK_MAX_RANGE_DAYS = {
    "1min": 30, "3min": 30, "5min": 30,
    "10min": 60, "15min": 60,
    "30min": 90, "60min": 90,
    "D": 180, "W": 180,
}


def expected_bars(start, end, interval):
    expected = {}
    day = start
    while day <= end:
        if NSE_CALENDAR.is_trading_day(day):
            if interval == "D":
                expected[datetime.combine(day, datetime.min.time(), timezone.utc)] = day
            else:
                opening, closing = _session_bounds(day)
                while opening < closing:
                    expected[opening] = day
                    opening += timedelta(minutes=1)
        day += timedelta(days=1)
    return expected


def broker_rows(payload, interval, expected, *, outside_dates=None, malformed=None):
    if not isinstance(payload, dict):
        raise ValueError(f"Kotak response is not a dict (got {type(payload).__name__}).")
    status = payload.get("status")
    # Accept case-insensitive status: the broker may return "SUCCESS", "Success" or "success".
    if not isinstance(status, str) or status.casefold() != "success":
        # Capture the actual status for diagnosis.
        raise ValueError(f"Kotak status is {status!r}, expected 'success'. "
                         f"Response keys: {sorted(payload.keys())}")
    # The broker may omit the interval field entirely. Accept a missing interval
    # (treat as matching the request) but reject a conflicting value.
    echoed_interval = payload.get("interval")
    if echoed_interval is not None and echoed_interval != interval:
        raise ValueError(f"Kotak interval is {echoed_interval!r}, expected {interval!r}.")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError(f"Kotak data is {type(data).__name__}, expected dict.")
    values = data.get("candles")
    if not isinstance(values, list):
        raise ValueError(f"Kotak data.candles is {type(values).__name__}, expected list.")
    rows, ignored = [], 0
    for value in values:
        try:
            if not isinstance(value, (list, tuple)) or len(value) < 6:
                ignored += 1
                if malformed is not None:
                    malformed.append(True)
                continue
            stamp, opening, high, low, closing, volume = value[:6]
            at = datetime.fromisoformat(stamp)
            if at.utcoffset() is None:
                raise ValueError("Missing timezone")
            day = at.astimezone(IST).date()
            key = (datetime.combine(day, datetime.min.time(), timezone.utc)
                   if interval == "D" else at.astimezone(timezone.utc))
            if key not in expected:
                if outside_dates is not None:
                    outside_dates.append(day.isoformat())
                ignored += 1
                continue
            rows.append(dict(unit=PRICE_UNIT_RUPEES, open=opening, high=high, low=low,
                             close=closing, volume=volume,
                             **({"date": day} if interval == "D" else {"timestamp": key})))
        except (TypeError, ValueError, AttributeError, OverflowError):
            ignored += 1
            if malformed is not None:
                malformed.append(True)
    return rows, ignored


def minute_day_reconciles(day_bars, daily_bar,
                          tolerance=MINUTE_VOLUME_TOLERANCE):
    """Return True when a session's traded minute bars reconcile to its daily bar."""
    if not day_bars or daily_bar is None or daily_bar.volume <= 0:
        return False
    minute_volume = sum(bar.volume for bar in day_bars)
    if abs(minute_volume - daily_bar.volume) > daily_bar.volume * tolerance:
        return False
    if max(bar.high for bar in day_bars) != daily_bar.high:
        return False
    if min(bar.low for bar in day_bars) != daily_bar.low:
        return False
    return True


class PilotCache(HistoricalCache):
    """Expose only verified-source, in-window candles to the research tools."""

    def __init__(self, daily_start, minute_start, end):
        self.end = end
        self.expected = {"D": expected_bars(daily_start, end, "D"),
                         "1min": expected_bars(minute_start, end, "1min")}
        super().__init__()

    def series(self, symbol, token, interval, **bounds):
        return [bar for bar in super().load_candles(symbol, token, source=SOURCE, **bounds)
                if bar.trade_timestamp in self.expected[interval]]

    def load_candles(self, symbol, token, **bounds):
        return self.series(symbol, token, "1min", **bounds)

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return self.series(symbol, token, "D", from_date=from_date, to_date=to_date)

    def coverage_in_window(self, symbol, token, from_date, to_date):
        bars = self.load_candles_daily(symbol, token, from_date, to_date)
        expected = sum(from_date <= day <= to_date for day in self.expected["D"].values())
        return dict(from_date=from_date.isoformat(), to_date=to_date.isoformat(),
                    fetched_window=len(bars), expected_window=expected,
                    completeness_window=len(bars) / expected if expected else 0)

    @staticmethod
    def opening_range(candles, opening_minutes=15):
        # The ranker passes daily bars. ORB is evaluated by the minute replay.
        return None


class PilotCacheDailyOnly(HistoricalCache):
    """Expose only verified-source, in-window daily candles for ranking.

    Used in daily-only mode where one-minute data is never requested.
    The ranker uses daily bars for coverage and indicator computation.
    """

    def __init__(self, daily_start, end):
        self.end = end
        self.expected = {"D": expected_bars(daily_start, end, "D")}
        super().__init__()

    def series(self, symbol, token, interval, **bounds):
        return [bar for bar in super().load_candles(symbol, token, source=SOURCE, **bounds)
                if bar.trade_timestamp in self.expected[interval]]

    def load_candles(self, symbol, token, **bounds):
        # In daily-only mode, return daily bars (no intraday available).
        return self.series(symbol, token, "D", **bounds)

    def load_candles_daily(self, symbol, token, from_date, to_date):
        return self.series(symbol, token, "D", from_date=from_date, to_date=to_date)

    def coverage_in_window(self, symbol, token, from_date, to_date):
        bars = self.load_candles_daily(symbol, token, from_date, to_date)
        expected = sum(from_date <= day <= to_date for day in self.expected["D"].values())
        return dict(from_date=from_date.isoformat(), to_date=to_date.isoformat(),
                    fetched_window=len(bars), expected_window=expected,
                    completeness_window=len(bars) / expected if expected else 0)

    @staticmethod
    def opening_range(candles, opening_minutes=15):
        # The ranker passes daily bars. ORB requires intraday data.
        return None


class HistoricalJob:
    def __init__(self):
        self.lock = Lock()
        self.state = {"status": "idle"}

    def snapshot(self):
        with self.lock:
            return deepcopy(self.state)

    def update(self, **fields):
        with self.lock:
            self.state.update(fields)

    def start(self, broker, permission_confirmed, *, daily_only=True):
        if permission_confirmed is not True:
            raise ValueError("Confirm that your Kotak data terms permit this historical research.")
        with self.lock:
            if self.state["status"] == "running":
                raise RuntimeError("A historical download is already running.")
            size = self.state.get("batch_size", 1)
            if self.state["status"] == "complete":
                size = BATCH_SIZES[min(BATCH_SIZES.index(size) + 1, len(BATCH_SIZES) - 1)]
            self.state = dict(status="running", completed=0, total=0, coverage=[], failures=[],
                              attempts=[], batch_size=size, daily_only=daily_only,
                              next_batch_size=BATCH_SIZES[min(BATCH_SIZES.index(size) + 1,
                                                              len(BATCH_SIZES) - 1)]
                              if size in BATCH_SIZES else None)
        Thread(target=self.run, args=(broker, size, daily_only), daemon=True,
               name="kotak-history").start()

    def run(self, broker, batch_size, daily_only=True):
        cache = None
        try:
            instruments = HistoricalCache.load_nse_instruments()
            ordered = sorted(instruments, key=lambda key: instruments[key]["symbol"])
            size = min(SAMPLE_SIZE, len(ordered))
            sampled_keys = [ordered[i * len(ordered) // size] for i in range(size)]
            sample = {key: instruments[key] for key in sampled_keys[:batch_size]}
            end = min(DEFAULT_HOLDOUT_FROM - timedelta(days=1),
                      datetime.now(IST).date() - timedelta(days=1))

            # Determine lookback windows respecting Kotak documented limits.
            # Daily: use up to 89 days (within the 180-day D limit).
            # Intraday: use up to 13 days (within the 30-day 1min limit).
            daily_start = end - timedelta(days=89)
            minute_start = end - timedelta(days=13) if not daily_only else None

            if daily_only:
                # Daily-only mode: only track D interval expected bars.
                cache = PilotCacheDailyOnly(daily_start, end)
                intervals = ("D",)
            else:
                # Fetch daily bars before one-minute bars so no-trade minute
                # confirmation can reconcile against the cached daily bar.
                cache = PilotCache(daily_start, minute_start, end)
                intervals = ("D", "1min")

            total_series = len(sample) * len(intervals)
            self.update(total=total_series, sample_size=len(sample), master_size=len(instruments),
                        through=end.isoformat(), daily_from=daily_start.isoformat(),
                        intraday_from=minute_start.isoformat() if minute_start else None,
                        daily_only=daily_only)
            complete = {}
            paused = None
            for token, stock in sample.items():
                symbol = stock["symbol"]
                for interval in intervals:
                    expected = cache.expected[interval]
                    found = cache.series(symbol, token, interval)
                    if interval == "D":
                        confirmed_dates = set(cache.confirmed_daily_absences(
                            symbol, token, SOURCE, daily_start, end))
                        confirmed = {key for key, day in expected.items()
                                     if day in confirmed_dates}
                    else:
                        confirmed = set(cache.confirmed_minute_absences(
                            symbol, token, SOURCE, minute_start, end)) & set(expected)

                    def unresolved_dates(series):
                        stamps = {bar.trade_timestamp for bar in series}
                        return {key for key in expected
                                if key not in stamps and key not in confirmed}

                    missing = unresolved_dates(found)
                    reused = len(found)
                    failure, skipped, stored = None, 0, 0
                    fetched_expected = set()
                    if missing and not paused:
                        days = [expected[key] for key in missing]
                        # Respect Kotak max range per interval by splitting requests.
                        max_range = KOTAK_MAX_RANGE_DAYS.get(interval, 180)
                        chunks = self._split_date_range(min(days), max(days), max_range)
                        for chunk_start, chunk_end in chunks:
                            if paused:
                                break
                            try:
                                payload = broker.historical_candles(token, interval, chunk_start, chunk_end)
                                chunk_expected = {k: v for k, v in expected.items()
                                                  if chunk_start <= v <= chunk_end}
                                malformed = []
                                rows, chunk_skipped = broker_rows(
                                    payload, interval, chunk_expected, malformed=malformed)
                                result = cache.store_candles(symbol, token, rows, SOURCE)
                                stored += result["stored"]
                                skipped += chunk_skipped + result["skipped"]
                                # Empty or structurally damaged responses are never
                                # eligible to confirm omitted bars/minutes.
                                if (rows and not malformed and not any(
                                    issue.kind == "invalid" for issue in result["issues"]
                                )):
                                    fetched_expected.update(chunk_expected)
                            except LiveCheckError as exc:
                                message = str(exc).lower()
                                if "rate limit" in message or "rate limited" in message:
                                    paused = "Kotak rate limit. Retry later to resume."
                                elif "session" in message or "sign in" in message or "http response" in message:
                                    paused = "Kotak session or historical access unavailable. Check sign-in and data entitlement."
                                failure = paused or "Kotak historical request failed."
                                break
                            except Exception:
                                failure = "Kotak historical request failed or returned invalid data."
                                break
                        diagnostic = getattr(broker, "historical_attempt", lambda: None)()
                        if diagnostic:
                            with self.lock:
                                self.state["attempts"].append({**diagnostic, "symbol": symbol,
                                                               "requested_interval": interval})
                        found = cache.series(symbol, token, interval)
                        missing = unresolved_dates(found)
                        latest_found = max((bar.trade_timestamp for bar in found), default=None)
                        expected_end = max(expected, default=None)
                        if (interval == "D" and failure is None and missing
                                and latest_found == expected_end
                                and len(found) > 0
                                and len(found) / len(expected) >= MIN_DAILY_COVERAGE_FOR_ABSENCES
                                and all(key in fetched_expected for key in missing)):
                            absent_keys = list(missing)
                            absent_dates = [expected[key] for key in absent_keys]
                            cache.record_daily_absences(symbol, token, absent_dates, SOURCE)
                            confirmed.update(absent_keys)
                            missing = unresolved_dates(found)
                        elif (interval == "1min" and failure is None and missing
                              and fetched_expected):
                            daily_bars = {bar.trade_date: bar for bar in
                                          cache.load_candles_daily(symbol, token,
                                                                   minute_start, end)}
                            missing_by_day = {}
                            for key in missing:
                                if key in fetched_expected:
                                    missing_by_day.setdefault(expected[key], []).append(key)
                            for day, keys in sorted(missing_by_day.items()):
                                daily_bar = daily_bars.get(day)
                                if daily_bar is None:
                                    continue
                                day_bars = [bar for bar in found if bar.trade_date == day]
                                if not minute_day_reconciles(day_bars, daily_bar):
                                    continue
                                cache.record_minute_absences(symbol, token, keys, SOURCE)
                                confirmed.update(keys)
                            missing = unresolved_dates(found)
                    elif missing:
                        failure = paused
                    latest = max((bar.trade_timestamp for bar in found), default=None)
                    target = max(expected, default=None)
                    if interval == "1min":
                        # No-trade minutes complete the window without creating
                        # a candle; freshness includes confirmed absent minutes.
                        covered = {bar.trade_timestamp for bar in found} | confirmed
                        latest_covered = max(covered, default=None)
                        fresh = latest_covered is not None and latest_covered == target
                    else:
                        fresh = latest is not None and latest == target
                    stamps = {bar.trade_timestamp for bar in found}
                    all_missing = {key for key in expected if key not in stamps}
                    confirmed_absent = len(all_missing & confirmed)
                    complete_series = fresh and not missing
                    if not daily_only and interval == "1min" and complete_series:
                        complete[token] = stock
                    if not complete_series and failure is None:
                        failure = "Missing expected historical timestamps."
                    with self.lock:
                        self.state["coverage"].append(dict(symbol=symbol, interval=interval,
                            stored=stored, reused=reused, present=len(found), expected=len(expected),
                            confirmed_absent=confirmed_absent, unresolved_missing=len(missing),
                            latest=latest.isoformat() if latest else None,
                            expected_latest=target.isoformat() if target else None, fresh=fresh, skipped=skipped))
                        if failure:
                            self.state["failures"].append(dict(symbol=symbol, interval=interval, reason=failure))
                        self.state["completed"] += 1

            # Run ranking on whatever daily data is available.
            ranking = MarketRanker(cache, sample, as_of=end, lookback_days=89).rank()

            comparison = None
            if not daily_only and complete:
                outcomes = compare_strategies(cache, complete, minute_start, end)["strategies"]
                comparison = {name: {key: value for key, value in result.items()
                                     if key in {"error", "trades", "total_pnl_inr", "total_fees_inr", "win_rate", "max_drawdown_inr"}}
                              for name, result in outcomes.items()}

            self.update(status="partial" if self.snapshot()["failures"] else "complete",
                        shortlist=[score.to_dict() for score in ranking.shortlist],
                        rejected=[score.to_dict() for score in ranking.rejected],
                        comparison=comparison, compared_symbols=len(complete))
        except Exception:
            self.update(status="failed", error="Historical pilot could not finish. Check the local NSE master and historical cache.")
        finally:
            if cache is not None:
                cache.close()

    @staticmethod
    def _split_date_range(start, end, max_days):
        """Split a date range into chunks that respect the maximum range per request."""
        chunks = []
        current = start
        while current <= end:
            chunk_end = min(current + timedelta(days=max_days - 1), end)
            chunks.append((current, chunk_end))
            current = chunk_end + timedelta(days=1)
        return chunks
