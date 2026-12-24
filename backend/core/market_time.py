"""Exchange dates, time zones, and MIS session policy times."""

from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
UTC = timezone.utc


def timestamp(value):
    if not isinstance(value, str):
        raise ValueError("A timestamp must be an ISO-8601 string with a UTC offset")
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("Timestamps require a UTC offset, e.g. +05:30")
    return result.astimezone(UTC)


def stamp(now):
    return now.astimezone(UTC).isoformat()


def utc_now():
    return datetime.now(UTC)


MIS_ENTRY_END = time(14, 30)
MIS_EXIT_WARNING = time(14, 45)
MIS_ESCALATE = time(15)
MIS_BROKER_CUTOFF = time(15, 5)


class NSECalendar:
    """NSE cash-market trading calendar.

    Trading days are India weekdays (Monday-Friday) that are not NSE holidays.
    The holiday set below is a starting point; the operator must verify and extend
    it against the official NSE holiday calendar for each year. No holiday is
    assumed confirmed simply because it appears here.
    """

    # NSE Capital Market circular NSE/CMTR/71775.
    HOLIDAYS_2026 = frozenset({
        date(2026, 1, 26),   # Republic Day
        date(2026, 3, 3),
        date(2026, 3, 26),
        date(2026, 3, 31),
        date(2026, 4, 3),
        date(2026, 4, 14),   # Dr. Babasaheb Ambedkar Jayanti
        date(2026, 5, 1),    # Maharashtra Day
        date(2026, 5, 28),
        date(2026, 6, 26),
        date(2026, 9, 14),
        date(2026, 10, 2),   # Gandhi Jayanti
        date(2026, 10, 20),
        date(2026, 11, 10),
        date(2026, 11, 24),
        date(2026, 12, 25),  # Christmas
    })

    def __init__(self, holidays=None):
        self._holidays = set(holidays or self.HOLIDAYS_2026)

    def add_holiday(self, d):
        """Add a holiday (operator-verified from the official NSE calendar)."""
        if isinstance(d, str):
            d = date.fromisoformat(d)
        self._holidays.add(d)

    def is_trading_day(self, d):
        """Return True if d is an NSE cash trading day (weekday, not a holiday)."""
        if isinstance(d, str):
            d = date.fromisoformat(d)
        if d.weekday() >= 5:
            return False
        return d not in self._holidays

    def previous_trading_day(self, d):
        """Return the most recent trading day on or before d."""
        if isinstance(d, str):
            d = date.fromisoformat(d)
        while not self.is_trading_day(d):
            d = date.fromordinal(d.toordinal() - 1)
        return d

    def next_trading_day(self, d):
        """Return the next trading day after d."""
        if isinstance(d, str):
            d = date.fromisoformat(d)
        d = date.fromordinal(d.toordinal() + 1)
        while not self.is_trading_day(d):
            d = date.fromordinal(d.toordinal() + 1)
        return d


NSE_CALENDAR = NSECalendar()


def current_trading_date(now=None):
    """Return the current NSE trading date in IST.

    If the current IST date is a trading day, return it. Otherwise return the
    previous trading day. The caller must still confirm the session date against
    the reviewed policy before trading.
    """
    if now is None:
        now = utc_now()
    elif callable(now):
        now = now()
    today = now.astimezone(IST).date()
    if NSE_CALENDAR.is_trading_day(today):
        return today
    return NSE_CALENDAR.previous_trading_day(today)


def ist_now():
    """Return the current time in India Standard Time."""
    return datetime.now(IST)
