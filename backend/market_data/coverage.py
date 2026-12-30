"""Point-in-time exchange coverage for daily and minute bars."""

from datetime import datetime, timedelta, timezone

from backend.core.market_time import NSE_CALENDAR
from backend.market_data.cache import _session_bounds

SOURCE = "kotak_dashboard_history"


def expected_bars(start, end, interval):
    expected = {}
    day = start
    while day <= end:
        if NSE_CALENDAR.is_historical_trading_day(day):
            if interval == "D":
                expected[datetime.combine(day, datetime.min.time(), timezone.utc)] = day
            else:
                opening, closing = _session_bounds(day)
                while opening < closing:
                    expected[opening] = day
                    opening += timedelta(minutes=1)
        day += timedelta(days=1)
    return expected
