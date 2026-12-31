"""Normalize adapter bars through the existing cache candle contract.

Handles UTC/IST timestamps, minute-start/minute-end conventions, daily exchange
dates, explicit rupees/paise units (single conversion point in
``_normalize_candle``), missing/negative volume, OHLC validation, holdout
protection and regular-session checks. No observation is fabricated.
"""

from __future__ import annotations

import math
import re
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from backend.core.market_time import IST, NSE_CALENDAR
from backend.market_data.cache import (
    HOLDOUT_FROM,
    SESSION_CLOSE,
    SESSION_OPEN,
    CandleError,
    _normalize_candle,
    _valid_ohlc,
)
from backend.market_data.datasets.models import (
    DatasetDescriptor,
    NormalizationError,
    NormalizedBar,
    RawBar,
)

SYMBOL_PATTERN = re.compile(r"^[A-Z0-9][A-Z0-9&-]{0,39}$")
TOKEN_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._&-]{0,39}$")
VALID_UNITS = {"rupees", "paise"}
MINUTES_PER_SESSION = 375  # 09:15 through 15:29 minute-start bars


def validate_identity(symbol: str, token: str) -> None:
    if not isinstance(symbol, str) or not SYMBOL_PATTERN.fullmatch(symbol):
        raise NormalizationError("invalid_identity", f"invalid canonical symbol {symbol!r}")
    if not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token):
        raise NormalizationError("invalid_identity", f"invalid instrument token {token!r}")


def _is_missing(value) -> bool:
    if value is None:
        return True
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    if isinstance(value, Decimal):
        return not value.is_finite()
    if isinstance(value, str):
        text = value.strip().lower()
        return not text or text in {"nan", "none", "null"}
    try:
        numeric = Decimal(str(value))
        return not numeric.is_finite()
    except (InvalidOperation, ValueError):
        return False


def _parse_volume(value, instrument_type: str, force_unavailable: bool) -> tuple[int, bool]:
    if force_unavailable:
        if not _is_missing(value):
            try:
                numeric = Decimal(str(value))
            except (InvalidOperation, ValueError):
                numeric = Decimal(0)
            if numeric.is_finite() and numeric < 0:
                raise NormalizationError("negative_volume", f"volume is negative: {value!r}")
        return 0, True
    if _is_missing(value):
        if instrument_type == "index":
            return 0, True
        raise NormalizationError("missing_volume", "volume is missing")
    try:
        numeric = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise NormalizationError("invalid_volume", f"volume is not numeric: {value!r}") from exc
    if not numeric.is_finite():
        if instrument_type == "index":
            return 0, True
        raise NormalizationError("missing_volume", f"volume is non-finite: {value!r}")
    if numeric < 0:
        raise NormalizationError("negative_volume", f"volume is negative: {value!r}")
    if numeric != numeric.to_integral_value():
        raise NormalizationError("invalid_volume", f"volume is not a whole number: {value!r}")
    if instrument_type == "index" and numeric == 0:
        # Index feeds generally report 0 because index volume is unavailable.
        return 0, True
    return int(numeric), False


def _intraday_timestamp(raw: RawBar, descriptor: DatasetDescriptor) -> tuple[datetime, date]:
    value = raw.timestamp
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise NormalizationError("invalid_timestamp", f"invalid timestamp {raw.timestamp!r}") from exc
    if not isinstance(value, datetime):
        raise NormalizationError("invalid_timestamp", "intraday bar requires a timestamp")
    if value.tzinfo is None or value.utcoffset() is None:
        raise NormalizationError("invalid_timestamp", "timestamp must be timezone-aware")

    ts_utc = value.astimezone(timezone.utc)
    if ts_utc.second or ts_utc.microsecond:
        raise NormalizationError(
            "invalid_timestamp",
            "timestamp must align to a whole minute",
            session_date=ts_utc.astimezone(IST).date(),
        )
    if descriptor.timestamp_convention == "minute_end":
        ts_utc -= timedelta(minutes=1)
    elif descriptor.timestamp_convention != "minute_start":
        raise NormalizationError(
            "invalid_timestamp",
            f"unsupported intraday timestamp convention {descriptor.timestamp_convention!r}",
        )

    local = ts_utc.astimezone(IST)
    session_date = local.date()
    if session_date >= HOLDOUT_FROM:
        raise NormalizationError(
            "holdout_excluded",
            f"session {session_date.isoformat()} is inside the protected holdout",
            session_date=session_date,
        )
    if raw.declared_date is not None and raw.declared_date != session_date:
        raise NormalizationError(
            "invalid_timestamp",
            "declared exchange date does not match the timestamp's IST date",
            session_date=session_date,
        )
    if not (SESSION_OPEN <= local.time() < SESSION_CLOSE):
        raise NormalizationError(
            "outside_regular_session",
            f"timestamp {local.isoformat()} is outside 09:15-15:30 IST",
            session_date=session_date,
        )
    try:
        if not NSE_CALENDAR.is_historical_trading_day(session_date):
            raise NormalizationError(
                "outside_regular_session",
                f"{session_date.isoformat()} is not a verified NSE trading day",
                session_date=session_date,
            )
    except NormalizationError:
        raise
    except ValueError as exc:
        raise NormalizationError(
            "outside_regular_session",
            f"cannot verify NSE calendar for {session_date.isoformat()}: {exc}",
            session_date=session_date,
        ) from exc
    if ts_utc > datetime.now(timezone.utc):
        raise NormalizationError(
            "future_timestamp",
            "future timestamp rejected",
            session_date=session_date,
        )
    return ts_utc, session_date


def _daily_date(raw: RawBar) -> date:
    value = raw.timestamp
    if isinstance(value, datetime):
        if value.tzinfo is None or value.utcoffset() is None:
            raise NormalizationError("invalid_timestamp", "daily timestamp must be aware")
        session_date = value.astimezone(IST).date()
    elif isinstance(value, date):
        session_date = value
    elif isinstance(value, str):
        try:
            session_date = date.fromisoformat(value[:10])
        except ValueError as exc:
            raise NormalizationError("invalid_timestamp", f"invalid date {value!r}") from exc
    else:
        raise NormalizationError("invalid_timestamp", "daily bar requires a date")
    if session_date >= HOLDOUT_FROM:
        raise NormalizationError(
            "holdout_excluded",
            f"session {session_date.isoformat()} is inside the protected holdout",
            session_date=session_date,
        )
    if session_date > datetime.now(IST).date():
        raise NormalizationError(
            "future_timestamp", "future daily date rejected", session_date=session_date
        )
    return session_date


def normalize_raw_bar(
    raw: RawBar,
    descriptor: DatasetDescriptor,
    *,
    symbol: str,
    token: str,
    instrument_type: str = "equity",
) -> NormalizedBar:
    """Normalize one raw bar and convert prices to paise exactly once."""
    validate_identity(symbol, token)
    intraday = descriptor.bar_interval == "1m"
    if intraday:
        ts_utc, session_date = _intraday_timestamp(raw, descriptor)
        minute_index = (
            (ts_utc.astimezone(IST).hour * 60 + ts_utc.astimezone(IST).minute)
            - (SESSION_OPEN.hour * 60 + SESSION_OPEN.minute)
        )
    else:
        session_date = _daily_date(raw)
        ts_utc = None
        minute_index = None
        if raw.declared_date is not None and raw.declared_date != session_date:
            raise NormalizationError(
                "invalid_timestamp",
                "declared exchange date does not match the daily exchange date",
                session_date=session_date,
            )

    if raw.issue_kind:
        raise NormalizationError(
            raw.issue_kind, raw.issue_message or "source row failed precheck",
            session_date=session_date if intraday or descriptor.bar_interval == "1d" else None,
        )

    volume, volume_unavailable = _parse_volume(
        raw.volume, instrument_type, raw.volume_unavailable
    )
    unit = raw.unit if raw.unit is not None else descriptor.price_unit
    if unit not in VALID_UNITS:
        raise NormalizationError(
            "invalid_price_unit",
            f"price unit must be explicitly 'rupees' or 'paise', got {unit!r}",
            session_date=session_date,
        )
    if unit == "paise":
        # Paise are integer storage units; fractional paise would otherwise be
        # truncated silently inside the shared conversion helper.
        for field_name in ("open", "high", "low", "close"):
            value = getattr(raw, field_name)
            try:
                numeric = Decimal(str(value))
            except (InvalidOperation, ValueError):
                continue  # Delegate malformed numeric errors to _normalize_candle.
            if numeric.is_finite() and numeric != numeric.to_integral_value():
                raise NormalizationError(
                    "invalid_price",
                    f"{field_name} has fractional paise value {value!r}",
                    session_date=session_date,
                )

    row: dict = {
        "open": raw.open,
        "high": raw.high,
        "low": raw.low,
        "close": raw.close,
        "volume": volume,
        "unit": unit,
    }
    if intraday:
        row["timestamp"] = ts_utc.isoformat()
    else:
        row["date"] = session_date.isoformat()

    try:
        candle = _normalize_candle(symbol, token, row)
    except (CandleError, InvalidOperation, ArithmeticError, TypeError, ValueError) as exc:
        kind = "invalid_price_unit" if "price unit" in str(exc) else "invalid_price"
        raise NormalizationError(
            kind, str(exc), session_date=session_date
        ) from exc

    reason = _valid_ohlc(candle)
    if reason:
        kind = "negative_volume" if reason == "negative volume" else "invalid_ohlc"
        raise NormalizationError(kind, reason, session_date=session_date)

    return NormalizedBar(
        candle=candle,
        session_date=session_date,
        intraday=intraday,
        source_symbol=raw.source_symbol,
        instrument_type=instrument_type,
        declared_unit=unit,
        volume_unavailable=volume_unavailable,
        isin=raw.isin,
        series=raw.series,
        minute_index=minute_index,
    )


def session_time_bounds(session_date: date) -> tuple[datetime, datetime]:
    """Return the regular-session UTC timestamp bounds for a session date."""
    open_ts = datetime.combine(session_date, SESSION_OPEN, IST).astimezone(timezone.utc)
    close_ts = datetime.combine(session_date, SESSION_CLOSE, IST).astimezone(timezone.utc)
    return open_ts, close_ts
