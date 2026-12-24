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
import math
from threading import Lock, Thread

from backend.backtesting.engine import DEFAULT_HOLDOUT_FROM
from backend.backtesting.comparison import compare_strategies
from kotak_live import LiveCheckError
from backend.core.market_time import IST, NSE_CALENDAR
from backend.market_data.cache import HistoricalCache, PRICE_UNIT_RUPEES, _session_bounds
from backend.market_data.ranking import DEFAULT_CONFIG, MarketRanker

SOURCE = "kotak_dashboard_history"
SAMPLE_SIZE = 40
BATCH_SIZES = (1, 5, 10, 20, SAMPLE_SIZE)
# Phase A allows an explicit expanded stock coverage target. Each run remains
# bounded by max_requests and by the Kotak per-interval date limits below.
MAX_TARGET_SIZE = 200
DEFAULT_MAX_REQUESTS = 100
PRE_RETRIEVAL_LOOKBACK_DAYS = 89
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


def minute_day_reconciliation(day_bars, daily_bar,
                              tolerance=MINUTE_VOLUME_TOLERANCE):
    """Return redacted reconciliation detail without ever fabricating bars."""
    if not day_bars:
        return {"reconciles": False, "reason": "No traded minute bars for session"}
    if daily_bar is None:
        return {"reconciles": False, "reason": "No cached daily bar for session"}
    if daily_bar.volume <= 0:
        return {"reconciles": False, "reason": "Cached daily volume is zero"}
    minute_volume = sum(bar.volume for bar in day_bars)
    volume_difference = minute_volume - daily_bar.volume
    volume_pct = volume_difference / daily_bar.volume * 100.0
    minute_high = max(bar.high for bar in day_bars)
    minute_low = min(bar.low for bar in day_bars)
    reasons = []
    if abs(volume_difference) > daily_bar.volume * tolerance:
        reasons.append(
            f"Minute volume differs from daily by {volume_difference:+,} shares "
            f"({volume_pct:+.2f}%; tolerance ±{tolerance * 100:.2f}%)"
        )
    if minute_high != daily_bar.high:
        reasons.append(
            f"Minute high {minute_high / 100:.2f} differs from daily {daily_bar.high / 100:.2f}"
        )
    if minute_low != daily_bar.low:
        reasons.append(
            f"Minute low {minute_low / 100:.2f} differs from daily {daily_bar.low / 100:.2f}"
        )
    return {
        "reconciles": not reasons,
        "reason": "; ".join(reasons) if reasons else "Reconciles with cached daily bar",
        "minute_bars": len(day_bars),
        "minute_volume": minute_volume,
        "daily_volume": daily_bar.volume,
        "volume_difference": volume_difference,
        "volume_difference_pct": round(volume_pct, 3),
        "minute_high": minute_high,
        "daily_high": daily_bar.high,
        "minute_low": minute_low,
        "daily_low": daily_bar.low,
    }


def minute_day_reconciles(day_bars, daily_bar,
                          tolerance=MINUTE_VOLUME_TOLERANCE):
    """Return True when a session's traded minute bars reconcile to its daily bar."""
    return minute_day_reconciliation(day_bars, daily_bar, tolerance)["reconciles"]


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


def prioritize_candidates(cache, instruments, as_of, from_date, *,
                          target, max_price_inr, min_average_volume):
    """Rank instruments before any broker request using only cached evidence.

    Cached daily bars provide liquidity and price/budget evidence. Instruments
    without cached bars are not rejected; they follow eligible cached symbols
    in deterministic symbol order and are evaluated after retrieval. Cached
    instruments already known to exceed the per-share budget or liquidity floor
    are skipped with an explicit rejection reason, avoiding wasted requests.
    """
    candidates, rejections = [], []
    for token, stock in instruments.items():
        symbol = stock.get("symbol") or ""
        try:
            bars = cache.load_candles_daily(symbol, token, from_date, as_of)
        except Exception:
            bars = []
        if not bars:
            candidates.append({
                "token": token, "symbol": symbol, "tier": 1, "score": 0.0,
                "cached_bars": 0, "price_inr": None, "average_volume": None,
                "reason": "No cached daily evidence; fetch candidate for evaluation",
            })
            continue
        price_inr = bars[-1].close / 100.0
        recent = [bar.volume for bar in bars[-20:]]
        average_volume = sum(recent) / len(recent) if recent else 0.0
        reason = None
        if price_inr > max_price_inr:
            reason = f"Price above budget INR {max_price_inr:g}"
        elif average_volume < min_average_volume:
            reason = f"Avg volume below {min_average_volume:,.0f}"
        if reason:
            rejections.append({
                "token": token, "symbol": symbol, "stage": "pre_retrieval", "reason": reason,
                "cached_bars": len(bars), "price_inr": round(price_inr, 2),
                "average_volume": round(average_volume, 2),
            })
            continue
        volume_score = min(100.0, 40.0 + 30.0 * math.log10(max(average_volume, 1.0) / 50000.0))
        value_score = max(0.0, 100.0 * (1.0 - price_inr / max_price_inr)) if max_price_inr > 0 else 0.0
        score = 0.6 * volume_score + 0.4 * value_score
        candidates.append({
            "token": token, "symbol": symbol, "tier": 0, "score": round(score, 4),
            "cached_bars": len(bars), "price_inr": round(price_inr, 2),
            "average_volume": round(average_volume, 2),
            "reason": "Eligible from cached liquidity and budget evidence",
        })
    candidates.sort(key=lambda item: (item["tier"], -item["score"], item["symbol"]))
    chosen = candidates[:target]
    selection = [{key: value for key, value in item.items() if key != "tier"} for item in chosen]
    rejections.sort(key=lambda item: item["symbol"])
    return chosen, selection, rejections


def _rate_limited_diagnostic(diagnostic):
    if not isinstance(diagnostic, dict):
        return False
    if diagnostic.get("deferred") or diagnostic.get("cooldown_seconds"):
        return True
    if str(diagnostic.get("http_status")) == "429":
        return True
    codes = diagnostic.get("broker_codes") or {}
    return any(str(key) == "429" or str(value) == "429" for key, value in codes.items())


def _auth_diagnostic(diagnostic):
    if not isinstance(diagnostic, dict):
        return False
    if str(diagnostic.get("http_status")) in {"401", "403"}:
        return True
    codes = diagnostic.get("broker_codes") or {}
    return any(str(value) in {"401", "403"} for value in codes.values())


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

    @staticmethod
    def _validate_options(target_size, max_price_inr, min_average_volume, max_requests):
        if target_size is not None:
            if isinstance(target_size, bool):
                raise ValueError("Coverage target must be a whole number.")
            try:
                target = int(target_size)
            except (TypeError, ValueError):
                raise ValueError("Coverage target must be a whole number.") from None
            if str(target) != str(target_size).strip() and not isinstance(target_size, int):
                raise ValueError("Coverage target must be a whole number.")
            if not 1 <= target <= MAX_TARGET_SIZE:
                raise ValueError(f"Coverage target must be between 1 and {MAX_TARGET_SIZE} stocks.")
        if max_price_inr is not None:
            if isinstance(max_price_inr, bool):
                raise ValueError("Maximum price per share must be a positive INR amount.")
            try:
                price = float(max_price_inr)
            except (TypeError, ValueError):
                raise ValueError("Maximum price per share must be a positive INR amount.") from None
            if not math.isfinite(price) or price <= 0:
                raise ValueError("Maximum price per share must be a positive INR amount.")
        if min_average_volume is not None:
            if isinstance(min_average_volume, bool):
                raise ValueError("Minimum average volume must be a non-negative whole number.")
            try:
                volume = int(min_average_volume)
            except (TypeError, ValueError):
                raise ValueError("Minimum average volume must be a non-negative whole number.") from None
            if str(volume) != str(min_average_volume).strip() and not isinstance(min_average_volume, int):
                raise ValueError("Minimum average volume must be a non-negative whole number.")
            if volume < 0:
                raise ValueError("Minimum average volume must be a non-negative whole number.")
        if max_requests is not None:
            if isinstance(max_requests, bool):
                raise ValueError("Maximum requests per run must be a positive whole number.")
            try:
                requests = int(max_requests)
            except (TypeError, ValueError):
                raise ValueError("Maximum requests per run must be a positive whole number.") from None
            if str(requests) != str(max_requests).strip() and not isinstance(max_requests, int):
                raise ValueError("Maximum requests per run must be a positive whole number.")
            if not 1 <= requests <= 1000:
                raise ValueError("Maximum requests per run must be between 1 and 1000.")

    def start(self, broker, permission_confirmed, *, daily_only=True, target_size=None,
              max_price_inr=None, min_average_volume=None, max_requests=None):
        if permission_confirmed is not True:
            raise ValueError("Confirm that your Kotak data terms permit this historical research.")
        self._validate_options(target_size, max_price_inr, min_average_volume, max_requests)
        with self.lock:
            if self.state["status"] == "running":
                raise RuntimeError("A historical download is already running.")
            explicit_target = target_size is not None
            if explicit_target:
                size = int(target_size)
            else:
                size = self.state.get("batch_size", 1)
                if self.state["status"] == "complete":
                    size = BATCH_SIZES[min(BATCH_SIZES.index(size) + 1, len(BATCH_SIZES) - 1)]
            next_size = (BATCH_SIZES[min(BATCH_SIZES.index(size) + 1, len(BATCH_SIZES) - 1)]
                         if size in BATCH_SIZES else None)
            options = dict(
                explicit_target=explicit_target,
                max_price_inr=(float(max_price_inr) if max_price_inr is not None
                               else float(DEFAULT_CONFIG["max_price_inr"])),
                min_average_volume=(int(min_average_volume) if min_average_volume is not None
                                    else int(DEFAULT_CONFIG["min_avg_volume"])),
                max_requests=(int(max_requests) if max_requests is not None else DEFAULT_MAX_REQUESTS),
            )
            self.state = dict(
                status="running", completed=0, total=0, coverage=[], failures=[], attempts=[],
                batch_size=size, target_size=size, coverage_target=size, daily_only=daily_only,
                next_batch_size=next_size, selection=[], candidate_rejections=[],
                max_price_inr=options["max_price_inr"],
                min_average_volume=options["min_average_volume"],
                max_requests=options["max_requests"], requests_made=0,
                paused_reason=None, cooldown_until=None, covered_symbols=0,
                coverage_target_met=False, minute_reconciliation_failures=[],
            )
        Thread(target=self.run, args=(broker, size, daily_only, options), daemon=True,
               name="kotak-history").start()

    def run(self, broker, batch_size, daily_only=True, options=None):
        options = options or {}
        explicit_target = bool(options.get("explicit_target", batch_size != 1))
        max_price_inr = float(options.get("max_price_inr", DEFAULT_CONFIG["max_price_inr"]))
        min_average_volume = int(options.get("min_average_volume", DEFAULT_CONFIG["min_avg_volume"]))
        max_requests = int(options.get("max_requests", DEFAULT_MAX_REQUESTS))
        cache = None
        try:
            end = min(DEFAULT_HOLDOUT_FROM - timedelta(days=1),
                      datetime.now(IST).date() - timedelta(days=1))

            # Determine lookback windows respecting Kotak documented limits.
            # Daily: use up to 89 days (within the 180-day D limit).
            # Intraday: use up to 13 days (within the 30-day 1min limit).
            daily_start = end - timedelta(days=PRE_RETRIEVAL_LOOKBACK_DAYS)
            minute_start = end - timedelta(days=13) if not daily_only else None
            selection_as_of = minute_start - timedelta(days=1) if minute_start else end
            try:
                instruments = (HistoricalCache.load_nse_instruments() if daily_only
                               else HistoricalCache.load_nse_instruments(as_of=selection_as_of))
            except FileNotFoundError:
                message = ("No cached NSE instrument master is available." if daily_only else
                           f"Replay requires a dated NSE instrument master on or before {selection_as_of}.")
                self.update(status="failed", error=message)
                return


            if daily_only:
                # Daily-only mode: only track D interval expected bars.
                cache = PilotCacheDailyOnly(daily_start, end)
                intervals = ("D",)
            else:
                # Fetch daily bars before one-minute bars so no-trade minute
                # confirmation can reconcile against the cached daily bar.
                cache = PilotCache(daily_start, minute_start, end)
                intervals = ("D", "1min")

            target = min(max(1, int(batch_size)), max(1, len(instruments)))
            if not instruments:
                target = 0
            chosen, selection, rejections = prioritize_candidates(
                cache, instruments, selection_as_of, daily_start, target=target,
                max_price_inr=max_price_inr, min_average_volume=min_average_volume,
            )
            sample = {item["token"]: instruments[item["token"]] for item in chosen}
            total_series = len(sample) * len(intervals)
            self.update(total=total_series, sample_size=len(sample), master_size=len(instruments),
                        eligible_size=len(instruments) - len(rejections),
                        through=end.isoformat(), daily_from=daily_start.isoformat(),
                        intraday_from=minute_start.isoformat() if minute_start else None,
                        daily_only=daily_only, target_size=target, coverage_target=target,
                        selection=selection, candidate_rejections=rejections,
                        max_price_inr=max_price_inr, min_average_volume=min_average_volume,
                        max_requests=max_requests, requests_made=0, explicit_target=explicit_target)
            complete = {}
            covered_symbols = 0
            paused = None
            cooldown_until = None
            requests_made = 0
            minute_reconciliation_failures = []

            def capture_attempt(symbol, interval, chunk_start, chunk_end):
                getter = getattr(broker, "historical_attempt", None)
                if not callable(getter):
                    return None
                try:
                    diagnostic = getter()
                except Exception:
                    return None
                if not diagnostic:
                    return None
                attempt = {
                    **diagnostic, "symbol": symbol, "requested_interval": interval,
                    "from_date": chunk_start.isoformat(), "to_date": chunk_end.isoformat(),
                }
                with self.lock:
                    self.state["attempts"].append(attempt)
                return attempt

            # Invalidate minute absences cached under the old heuristic before
            # processing. The current code never auto-confirms inferred gaps
            # (lines 594-605), so any pre-existing minute_absences records are
            # stale and must not be trusted.
            if not daily_only:
                cache.purge_minute_absences(SOURCE)

            for token, stock in sample.items():
                symbol = stock["symbol"]
                symbol_complete = True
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
                    requested_ranges = []
                    if missing and not paused:
                        max_range = KOTAK_MAX_RANGE_DAYS.get(interval, 180)
                        chunks = self._missing_date_spans(missing, expected, max_range)
                        for chunk_start, chunk_end in chunks:
                            if paused:
                                break
                            if requests_made >= max_requests:
                                paused = (f"Request limit of {max_requests} reached. "
                                          "Rerun to resume from cached candles.")
                                break
                            requests_made += 1
                            self.update(requests_made=requests_made)
                            payload = None
                            try:
                                payload = broker.historical_candles(token, interval, chunk_start, chunk_end)
                                requested_ranges.append([chunk_start.isoformat(), chunk_end.isoformat()])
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
                                    paused = ("Kotak session or historical access unavailable. "
                                              "Sign in to Kotak and confirm historical data permission.")
                                failure = paused or "Kotak historical request failed."
                                break
                            except ValueError:
                                failure = "Kotak historical response failed validation."
                                break
                            except Exception:
                                failure = "Kotak historical request failed or returned invalid data."
                                break
                            finally:
                                diagnostic = capture_attempt(symbol, interval, chunk_start, chunk_end)
                                if _rate_limited_diagnostic(diagnostic):
                                    paused = "Kotak rate limit. Retry later to resume."
                                    cooldown_until = diagnostic.get("retry_at")
                                elif _auth_diagnostic(diagnostic):
                                    paused = ("Kotak session or historical access unavailable. "
                                              "Sign in to Kotak and confirm historical data permission.")
                        found = cache.series(symbol, token, interval)
                        missing = unresolved_dates(found)
                        if paused and missing and failure is None:
                            failure = paused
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
                                detail = minute_day_reconciliation(day_bars, daily_bar)
                                # Never auto-confirm missing minutes as no-trade
                                # based on statistical reconciliation alone. Volume,
                                # high and low matching within tolerance does not
                                # prove that missing minutes had no trades. A dropped
                                # opening-range minute can satisfy all three checks
                                # and still change a strategy signal. Keep omissions
                                # unresolved unless the source explicitly establishes
                                # no trades.
                                minute_reconciliation_failures.append(dict(
                                    symbol=symbol, trade_date=day.isoformat(),
                                    unresolved_minutes=len(keys), **detail,
                                ))
                            missing = unresolved_dates(found)
                    elif missing:
                        failure = paused
                    latest = max((bar.trade_timestamp for bar in found), default=None)
                    target_timestamp = max(expected, default=None)
                    if interval == "1min":
                        # No-trade minutes complete the window without creating
                        # a candle; freshness includes confirmed absent minutes.
                        covered = {bar.trade_timestamp for bar in found} | confirmed
                        latest_covered = max(covered, default=None)
                        fresh = latest_covered is not None and latest_covered == target_timestamp
                    else:
                        fresh = latest is not None and latest == target_timestamp
                    stamps = {bar.trade_timestamp for bar in found}
                    all_missing = {key for key in expected if key not in stamps}
                    confirmed_absent = len(all_missing & confirmed)
                    complete_series = fresh and not missing
                    if not complete_series:
                        symbol_complete = False
                    if not daily_only and interval == "1min" and complete_series:
                        complete[token] = stock
                    if not complete_series and failure is None:
                        failure = "Missing expected historical timestamps."
                    coverage_ratio = ((len(found) + confirmed_absent) / len(expected)
                                      if expected else 1.0)
                    with self.lock:
                        self.state["coverage"].append(dict(
                            symbol=symbol, interval=interval,
                            stored=stored, reused=reused, present=len(found), expected=len(expected),
                            confirmed_absent=confirmed_absent, unresolved_missing=len(missing),
                            latest=latest.isoformat() if latest else None,
                            expected_latest=target_timestamp.isoformat() if target_timestamp else None,
                            fresh=fresh, skipped=skipped, requested_ranges=requested_ranges,
                            coverage_ratio=round(coverage_ratio, 4),
                            target_met=complete_series,
                        ))
                        if failure:
                            self.state["failures"].append(dict(
                                symbol=symbol, interval=interval, reason=failure))
                        self.state["completed"] += 1
                if symbol_complete:
                    covered_symbols += 1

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
                        comparison=comparison, compared_symbols=len(complete),
                        requests_made=requests_made, paused_reason=paused,
                        cooldown_until=cooldown_until, covered_symbols=covered_symbols,
                        coverage_target_met=covered_symbols >= target and bool(sample),
                        minute_reconciliation_failures=minute_reconciliation_failures)
        except Exception:
            self.update(status="failed", error="Historical pilot could not finish. Check the local NSE master and historical cache.")
        finally:
            if cache is not None:
                cache.close()

    @staticmethod
    def _missing_date_spans(missing, expected, max_days):
        """Return only contiguous missing trading-date spans, split to API limits."""
        missing_days = {expected[key] for key in missing}
        trading_days = sorted(set(expected.values()))
        runs, current = [], []
        for day in trading_days:
            if day in missing_days:
                current.append(day)
            elif current:
                runs.append(current)
                current = []
        if current:
            runs.append(current)
        chunks = []
        for run in runs:
            chunks.extend(HistoricalJob._split_date_range(run[0], run[-1], max_days))
        return chunks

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
